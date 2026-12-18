"""Offline task progress, with real queue plans and account marker ownership."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest
from unittest.mock import Mock, patch

from alpha_research.application.queries.service import QueryService
from alpha_research.application.queries.dataset_progress import task_slots
from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.state.store import atomic_write_json, file_sha256
from alpha_research.workflows.regular.field_pipeline.groups import group_child_path


class DatasetProgressTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.tid = "a" * 32
        self.cid = "b" * 32
        self.rid = "regular:campaign:" + self.cid
        self.binding = SimpleNamespace(root=self.root, layout="isolated")
        self.tasks = Mock()
        self.tasks.binding.return_value = self.binding
        self.task = dict(task_id=self.tid, status="running", workflow="regular", slots=3,
                         args=["run-campaign", "--dataset=alpha", "--dataset=bravo"])
        self.tasks.load.side_effect = lambda _: dict(self.task)
        self.service = QueryService(root=self.root, tasks=self.tasks)
        self.queue = dict(active=[self.tid], waiting=[], paused=False)
        self.campaign = self.root / "state/research_v1_1/campaign_runs" / (self.cid + ".json")

    def view(self):
        return self.service.task_view(self.tid, self.queue)

    def batch(self, n, dataset, states, *, total=5, done=3, universe="TOP500", owner=None):
        batch = self.root / "runs/HKG/D1" / universe / dataset / f"20261218_1100{n:02d}_abcdef12"
        fields = [f"f{i}" for i in range(total)]
        atomic_write_json(batch / "batch_context.json", {
            "started_at": f"2026-12-18T11:00:{n:02d}+08:00", "field_research": True,
            "scope": {"universe": universe}, "dataset_id": dataset, "research_id": owner or self.rid,
            "fields": [{"id": fid} for fid in fields]})
        atomic_write_json(batch / "dataset_semantic_profile.json", {
            "complete": done == total, "profile": {"fields": [{"field_id": fid} for fid in fields[:done]]}})
        groups = []
        for i, (size, state) in enumerate(states, 1):
            groups.append({"group": i, "size": size, "sha256": f"{i:064x}"})
            child = group_child_path(batch, i)
            if state == "SKIP":
                atomic_write_json(child / "execution_failure.json", {
                    "status": "UNSUBMITTED", "reason": "simulation_budget_insufficient_family",
                    "group_sha256": groups[-1]["sha256"]})
            elif state is not None:
                atomic_write_json(child / "simulation_intent.json", {"status": state})
                if state == "READ_BACK":
                    atomic_write_json(child / "results.json", {"alpha_ids": ["A"]})
        atomic_write_json(batch / "field_research_plan.json", {
            "schema_version": 2, "dataset_id": dataset, "target_field_ids": fields,
            "generation_complete": done == total, "groups": groups})
        return batch

    def test_latest_batch_fields_cumulative_counts_and_untouched_schedule(self):
        atomic_write_json(self.campaign, {"campaign_id": self.cid, "items": [
            {"dataset_id": "alpha"}, {"dataset_id": "bravo"}, {"dataset_id": "charlie"}],
            "running_batches": [{"item_index": 0}, {"item_index": 1}]})
        self.batch(1, "alpha", [(3, "READ_BACK")], done=5)
        self.batch(2, "alpha", [(2, "PREPARED"), (5, None), (4, "POSTING"),
                                 (3, "RESPONSE_RECEIVED"), (2, "SKIP")],
                   total=8, done=8, universe="TOP800")
        self.batch(3, "bravo", [])
        view = self.view()
        q = view["expression_queue"]
        self.assertEqual(q["published_expressions"], 19)
        self.assertEqual((q["waiting"], q["waiting_expressions"]), (2, 7))
        self.assertEqual((q["read_back"], q["budget_skipped"], q["submitted"]), (1, 1, 2))
        a, b, c = q["datasets"]
        self.assertEqual((a["published_expressions"], a["waiting_expressions"]), (19, 7))
        self.assertEqual((a["analyzed_fields"], a["total_fields"], a["universe"]), (8, 8, "TOP800"))
        self.assertEqual((b["analyzed_fields"], b["total_fields"], b["stage"]), (3, 5, "analyzing"))
        self.assertEqual((c["dataset_id"], c["stage"], c["total_fields"]), ("charlie", "scheduled", None))
        self.assertFalse(q["incomplete"])
        self.assertEqual([s["state"] for s in view["slot_activity"]], ["unavailable"] * 3)
        self.assertNotIn("datasets", self.service.expression_queue(self.tid))

    def test_newly_dispatched_scope_does_not_reuse_previous_progress(self):
        self.batch(1, "alpha", [(3, "READ_BACK")], done=5)
        atomic_write_json(self.campaign, {"campaign_id": self.cid,
            "items": [{"dataset_id": "alpha", "universe": "TOP800"}],
            "active_item": 0, "active_started_at": "2026-12-18T11:00:02+08:00"})
        row = self.view()["expression_queue"]["datasets"][0]
        self.assertEqual((row["stage"], row["analyzed_fields"], row["universe"]), ("preparing", None, "TOP800"))
        batch = self.batch(3, "alpha", [], done=0, universe="TOP800")
        (batch / "field_research_plan.json").unlink()
        (batch / "dataset_semantic_profile.json").unlink()
        current = self.view()["expression_queue"]["datasets"][0]
        self.assertEqual((current["analyzed_fields"], current["total_fields"], current["published_expressions"]),
                         (0, 5, 3))

    def test_unknowns_and_conflicting_field_ids_fail_closed_without_hiding_siblings(self):
        batch = self.batch(1, "alpha", [(8, "OUTCOME_UNKNOWN"), (1, None)])
        atomic_write_json(batch / "dataset_semantic_profile.json",
                          {"profile": {"fields": [{"field_id": "f1"}, {"field_id": "f1"}]}})
        self.batch(2, "bravo", [(2, "PREPARED")])
        q = self.view()["expression_queue"]
        self.assertTrue(q["incomplete"])
        self.assertEqual((q["unresolved"], q["waiting_expressions"]), (1, 3))
        self.assertIsNone(q["datasets"][0]["analyzed_fields"])
        self.assertEqual(q["datasets"][0]["stage"], "blocked")
        self.assertEqual(q["datasets"][1]["analyzed_fields"], 3)

    def test_shared_workspace_never_includes_another_owner_or_its_expression_counts(self):
        self.binding.layout, self.binding.research_id = "shared", self.rid
        self.batch(2, "alpha", [(5, "READ_BACK")], owner="foreign")
        self.batch(1, "alpha", [(3, None)], done=4)
        self.batch(3, "other_only", [(7, None)], owner="foreign")
        q = self.view()["expression_queue"]
        self.assertEqual((q["published_expressions"], q["waiting_expressions"]), (3, 3))
        self.assertEqual([d["dataset_id"] for d in q["datasets"]], ["alpha", "bravo"])
        self.assertEqual(q["datasets"][0]["analyzed_fields"], 4)

    def test_prestudy_and_other_workflows_keep_their_own_counts(self):
        for workflow, first in (("regular", "prestudy-fields"), ("super", "run-super"),
                                ("optimization", "optimize")):
            self.task.update(workflow=workflow, args=[first])
            self.assertNotIn("datasets", self.view()["expression_queue"])


class SlotActivityTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.client = Mock(catalog_account="offline")
        self.runtime = BrainAccountRuntime(self.root / "state", client=self.client, snapshot_root=self.root / "catalog")
        self.addCleanup(self.runtime.close)
        self.runtime.identity.namespace = lambda: "local-account"
        self.runtime.allocator.acquire("task", 3, timeout=0)
        self.pending = []
        self.runtime.ledger = Mock()
        self.runtime.ledger.pending.side_effect = lambda _: list(self.pending)
        self.runtime.ledger.owner.side_effect = lambda path, marker: marker["task_id"]

    def marker(self, n, size, *, status="SUBMITTED", task="task", label="production", dataset="alpha"):
        batch = f"20261218_1200{n:02d}_abcd1234"
        base = self.root / "cases/case/sessions/run/batches" / (batch + "_" + label)
        request = base.with_suffix(".request.json")
        atomic_write_json(request, {"case_key": "case", "run_id": "run", "batch_id": batch,
            "label": label, "dataset_id": dataset, "variants": [{"expression": "hidden_payload"}] * size})
        marker = dict(task_id=task, account_namespace="local-account", request_sha256=file_sha256(request),
                      submission_attempt_id=str(n), receipt_sha256="f" * 64, post_started_at=str(n))
        atomic_write_json(base.with_suffix(".progress.json"), {**marker, "status": status,
                          "resume_url": "/simulations/secret_reference"})
        entry = (base.with_suffix(".post_started.json"), marker)
        self.pending.append(entry)
        return entry

    def view(self):
        tasks = Mock()
        tasks.binding.return_value = SimpleNamespace(root=self.root, layout="isolated")
        tasks.load.return_value = {"task_id": "task", "status": "running", "slots": 3,
                                   "workflow": "regular", "args": ["run-campaign"]}
        service = QueryService(root=self.root, tasks=tasks, runtime=self.runtime)
        return service.task_view("task", {"active": ["task"], "waiting": []})

    def test_single_scan_verified_group_sizes_no_cross_task_leak_and_stable_slot_numbers(self):
        first = self.marker(1, 2)
        self.marker(2, 6, dataset="bravo")
        self.marker(3, 8, task="other", dataset="foreign")
        row = self.view()
        self.assertEqual(self.runtime.ledger.pending.call_count, 1)
        self.assertEqual((row["reserved_slots"], row["pending_simulations"]), (3, 2))
        slots = row["slot_activity"]
        self.assertEqual([(s["number"], s["state"], s["expressions"]) for s in slots],
                         [(1, "submitted", 2), (2, "submitted", 6), (3, "idle", 0)])
        for value in ("hidden_payload", "secret_reference", "foreign", "local-account", "abcd1234"):
            self.assertNotIn(value, json.dumps(slots))
        self.pending.remove(first)
        self.assertEqual(self.view()["slot_activity"][1]["dataset_id"], "bravo")
        self.marker(4, 1, dataset="charlie", label="probe_1")
        slots = self.view()["slot_activity"]
        self.assertEqual((slots[0]["kind"], slots[0]["expressions"]), ("diagnostic", 1))
        self.assertEqual(slots[1]["dataset_id"], "bravo")
        self.client.request.assert_not_called()

    def test_ambiguous_marker_never_becomes_free_or_confirmed(self):
        self.marker(1, 3, status="SUBMITTING")
        self.marker(2, 2)[1]["request_sha256"] = "a" * 64
        self.marker(3, 1)[1]["account_namespace"] = None
        slots = self.view()["slot_activity"]
        self.assertEqual([s["state"] for s in slots], ["unconfirmed"] * 3)
        self.assertEqual([s["expressions"] for s in slots], [3, None, None])
        self.assertEqual(self.runtime.capacity_snapshot()["pending"], 3)
        self.assertNotIn("occupied_slots", self.runtime.capacity_snapshot())

    def test_missing_account_cannot_confirm_an_accountless_receipt(self):
        self.runtime.identity.namespace = lambda: None
        self.marker(1, 4)[1].pop("account_namespace")
        slot = self.view()["slot_activity"][0]
        self.assertEqual(slot["state"], "unconfirmed")
        self.assertIsNone(slot["expressions"])
        self.assertIsNone(slot["dataset_id"])

    def test_unallocated_and_missing_detail_do_not_manufacture_running_counts(self):
        self.runtime.allocator.release("task")
        self.assertEqual([s["state"] for s in self.view()["slot_activity"]], ["unallocated"] * 3)
        unavailable = task_slots({"slots": 2, "reserved_slots": 2, "pending_simulations": 1}, {})
        self.assertTrue(all(s["state"] == "unavailable" and s["expressions"] is None for s in unavailable))
