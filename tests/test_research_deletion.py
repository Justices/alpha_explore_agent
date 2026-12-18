"""Permanent local deletion uses owned paths and never starts external work."""

import hashlib
import json
from contextlib import nullcontext
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from alpha_research.application.task_maintenance import TaskMaintenance
from alpha_research.application.queries.task_actions import action_projection
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.orchestration.tasks.supervisor import TaskSupervisor
from workbench.application.commands import WorkbenchCommands
from alpha_research.application.queries.service import QueryService
from alpha_research.integrations.brain.runtime.ledger import SubmissionLedger
from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.orchestration.recovery.repository import RecoveryJournalRepository
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.deletion import LocalDeletionTransaction
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.state.workspaces import WorkspaceBinding, WorkspaceRegistry
from alpha_research.workflows.regular.campaign.repository import CampaignRepository
from workbench.application.actions import research_action
from workbench.application.workspace import WorkbenchWorkspace


class ResearchDeletionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.tasks = TaskRepository(self.root)
        self.task_id, self.campaign_id = "a" * 32, "c" * 32
        self.tasks.save({"task_id": self.task_id, "launch_id": "b" * 32, "status": "exited"})
        self.workspace = self.tasks.workspace(self.task_id)
        self.campaign = self.workspace / "state/research_v1_1/campaign_runs" / (self.campaign_id + ".json")
        atomic_write_json(self.campaign, {"campaign_id": self.campaign_id, "status": "unresolved"})
        self.batch = self.workspace / "runs/EUR/D1/TOP400/acquisition_model/20261204_153853_91e78582"
        atomic_write_json(self.batch / "batch_context.json", {
            "research_id": "regular:campaign:" + self.campaign_id,
            "platform_case_key": "case1", "platform_run_id": "run1",
        })
        atomic_write_json(self.batch / "execution/group/simulation_intent.json", {"status": "OUTCOME_UNKNOWN"})
        self.marker = self.workspace / "state/platform/cases/case1/sessions/run1/batches/one.post_started.json"
        atomic_write_json(self.marker, {"task_id": self.task_id, "account_namespace": "fixture",
                                       "request_sha256": "1" * 64, "submission_keys": ["2" * 64]})
        atomic_write_json(self.marker.with_name("one.progress.json"), {"status": "SUBMITTING"})
        for relative in (
            "state/logs/model_budget/usage.json", "state/logs/model_calls/call.record.json",
            "state/research_v1_1/candidate/evaluation.json", "state/campaigns/case1.json",
            "state/simulation_budgets/usage.json", "state/platform/tag_plans/tag.json",
        ):
            atomic_write_json(self.workspace / relative, {"research_id": "regular:campaign:" + self.campaign_id})
        atomic_write_json(self.root / "state/research_operations" / (self.task_id + ".json"), {"task_id": self.task_id})
        atomic_write_json(self.tasks.stop_path(self.task_id), {"stop": True})

    def test_unknown_receipts_and_all_isolated_task_files_are_deleted(self):
        other = "d" * 32
        self.tasks.save({"task_id": other, "launch_id": "e" * 32, "status": "exited"})
        keep = self.tasks.workspace(other) / "runs/keep.json"
        atomic_write_json(keep, {"keep": True})
        before = hashlib.sha256(keep.read_bytes()).hexdigest()
        self.assertEqual(len(list(SubmissionLedger(self.root / "state").pending("fixture"))), 1)
        try:
            result = TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
        except ValueError as exc:
            self.fail(f"Explicit permanent deletion must accept an unknown receipt: {exc}")
        self.assertEqual(result["deleted"], self.campaign_id)
        self.assertFalse(self.tasks.directory(self.task_id).exists())
        self.assertFalse((self.root / "state/research_operations" / (self.task_id + ".json")).exists())
        self.assertFalse((self.root / "state" / ("task-" + self.task_id + ".stop")).exists())
        self.assertEqual(len(list(SubmissionLedger(self.root / "state").pending("fixture"))), 0)
        self.assertEqual([row["task_id"] for row in self.tasks.list()], [other])
        self.assertEqual(hashlib.sha256(keep.read_bytes()).hexdigest(), before)
        self.assertFalse(list(self.root.glob(".delete-*")))

    def interrupted_campaign(self):
        row = self.tasks.load(self.task_id)
        row.update(status="execution_unknown", active_workflow="regular", workflow="regular",
                   research_contract_version=RESEARCH_CONTRACT_VERSION, args=["run-campaign"],
                   created_at="2026-12-18T00:00:00+00:00", campaign_id=self.campaign_id,
                   stop_requested=True, local_exit_verified=False)
        self.tasks.save(row)
        self.manifest, _, self.lease = self.tasks.launch_paths(self.task_id, row["launch_id"])
        atomic_write_json(self.manifest, {"schema_version": 1, "task_id": self.task_id,
                                         "launch_id": row["launch_id"], "status": "running"})
        self.binding = self.tasks.binding(self.task_id)
        self.supervisor = TaskSupervisor(tasks=self.tasks, admission=Mock(), launcher=Mock(),
                                         configuration=Mock(), recovery=Mock(), migrations=Mock())
        self.addCleanup(self.supervisor.close)
        return row

    def list_hint(self):
        with patch("alpha_research.application.queries.service.action_projection",
                   side_effect=AssertionError("summary loaded action evidence")), patch(
                   "alpha_research.application.queries.research.progress.preflight",
                   side_effect=AssertionError("summary read a model ledger")):
            page = QueryService(root=self.root, tasks=self.tasks).task_list(
                {"active": (), "waiting": (), "paused": False}, view="summary", page=1)
        self.assertNotIn("action_tokens", page["items"][0])
        return page["items"][0]

    def test_confirmed_interruption_can_be_deleted_in_list_and_commands_without_a_fake_exit(self):
        original = self.interrupted_campaign()
        self.assertTrue(self.list_hint()["can_request_delete"])
        self.assertIn("delete", action_projection(original, self.binding)["available_actions"])
        # The compatibility endpoint removes Campaign evidence, not just the task.
        with self.assertRaisesRegex(ValueError, "退出"):
            TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
        confirmed = self.supervisor.acknowledge_exit(self.task_id)
        self.assertEqual(confirmed["status"], "execution_unknown")
        self.assertEqual(confirmed["exit_acknowledged_launch_id"], original["launch_id"])
        self.assertFalse(confirmed["local_exit_verified"])
        summary = self.list_hint()
        self.assertTrue(summary["can_request_delete"])
        self.assertTrue(summary["exit_confirmed"])
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        self.addCleanup(workspace.close)
        view = workspace.queries().task_view(self.task_id, workspace.queue())
        self.assertIn("delete", view["available_actions"])
        self.assertNotIn("acknowledge", view["available_actions"])
        self.assertNotIn("stop", view["available_actions"])
        request = {"task_id": self.task_id, "action": "delete",
                   "launch_id": summary["launch_id"], "revision": summary["revision"],
                   "action_token": view["action_tokens"]["delete"]}
        with patch.object(workspace, "open", side_effect=AssertionError("deletion must stay local")):
            with self.assertRaises(ValueError):
                WorkbenchCommands(workspace).execute("/api/tasks", dict(request, action_token="bad"), None)
            self.assertTrue(self.campaign.exists())
            code, response = WorkbenchCommands(workspace).execute("/api/tasks", request, None)
        self.assertEqual(code, 200)
        self.assertEqual(response, {"deleted": self.campaign_id, "task_id": self.task_id})
        self.assertFalse(self.tasks.exists(self.task_id))
        self.assertTrue(self.marker.is_file())

    def test_existing_confirmation_needs_same_superseded_launch_and_clear_leases(self):
        row = self.interrupted_campaign()
        row["exit_acknowledged_at"] = "2026-12-18T01:00:00+00:00"
        self.tasks.save(row)
        self.assertTrue(self.list_hint()["can_request_delete"])
        self.assertFalse(self.list_hint()["exit_confirmed"])
        self.assertIn("acknowledge", action_projection(row, self.binding)["available_actions"])
        saved = json.loads(self.manifest.read_text(encoding="utf-8"))
        for changes in ({"task_id": "f" * 32}, {"launch_id": "e" * 32},
                        {"started_at": "2026-12-18T02:00:00+00:00"}):
            atomic_write_json(self.manifest, {**saved, "status": "superseded", **changes})
            with self.assertRaises(ValueError):
                TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
        atomic_write_json(self.manifest, {**saved, "status": "superseded"})
        self.assertTrue(self.list_hint()["can_request_delete"])
        for busy in (self.lease, self.tasks.execution_lock(self.task_id)):
            with SingleWriterLock(busy):
                self.assertFalse(self.list_hint()["can_request_delete"])
                with self.assertRaises(WriterLockError):
                    TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
            self.assertTrue(self.campaign.exists())
        TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
        self.assertFalse(self.campaign.exists())

    def test_new_launch_never_inherits_exit_confirmation_but_may_be_removed_from_queue(self):
        self.interrupted_campaign()
        self.supervisor.open(background=False)
        previous = self.supervisor.acknowledge_exit(self.task_id)
        old_launch = previous["launch_id"]
        new = self.supervisor.enqueue(previous, ["run-campaign"], "regular")
        self.assertNotEqual(old_launch, new["launch_id"])
        self.assertNotIn("exit_acknowledged_at", new)
        self.assertNotIn("exit_acknowledged_launch_id", new)
        self.assertTrue(self.list_hint()["can_request_delete"])
        self.assertIn("stop", action_projection(new, self.binding)["available_actions"])
        new.update(status="execution_unknown", exit_acknowledged_at="2026-12-18T01:00:00+00:00",
                   exit_acknowledged_launch_id=old_launch)
        self.tasks.save(new)
        self.assertIn("delete", action_projection(new, self.binding)["available_actions"])
        self.assertIn("acknowledge", action_projection(new, self.binding)["available_actions"])
        with self.assertRaises(ValueError):
            TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
        self.assertTrue(self.campaign.exists())

    @staticmethod
    def task_request(row):
        return {"action": "delete", **{key: row[key] for key in ("task_id", "launch_id", "revision")}}

    def test_missing_deletion_version_is_rejected_before_starting_a_runtime(self):
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        commands = WorkbenchCommands(workspace)
        request = self.task_request(self.tasks.load(self.task_id))
        with patch.object(workspace, "open", side_effect=AssertionError("unexpected platform startup")):
            for field in ("launch_id", "revision", "task_id"):
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, "版本"):
                    commands.execute("/api/tasks", {k: v for k, v in request.items() if k != field}, None)
        self.assertTrue(self.tasks.exists(self.task_id))

    def test_interrupted_task_deletion_preserves_unknown_occupancy_without_acknowledgement(self):
        row = self.interrupted_campaign()
        row.update(old_process_may_be_running=True, stop_requested=False)
        self.tasks.save(row)
        before = self.marker.read_bytes()
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        view = workspace.queries().task_view(self.task_id, workspace.queue())
        self.assertFalse(view["exit_confirmed"])
        self.assertTrue({"stop", "delete", "acknowledge"}.issubset(view["available_actions"]))
        self.assertTrue(self.list_hint()["can_request_delete"])
        with patch.object(workspace, "open", side_effect=AssertionError("local task deletion only")):
            code, _ = WorkbenchCommands(workspace).execute("/api/tasks", self.task_request(row), None)
        self.assertEqual(code, 200)
        self.assertEqual(self.tasks.list(), [])
        self.assertFalse(self.tasks.exists(self.task_id))
        self.assertEqual(json.loads(self.manifest.read_text(encoding="utf-8"))["status"], "superseded")
        self.assertEqual(self.marker.read_bytes(), before)
        ledger = SubmissionLedger(self.root / "state")
        marker, = ledger.pending("fixture")
        self.assertEqual(ledger.owner(*marker), self.task_id)
        with self.assertRaisesRegex(ValueError, "已删除"):
            self.tasks.operation(self.task_id)
        with self.assertRaisesRegex(ValueError, "已删除"):
            self.tasks.save({"task_id": self.task_id, "status": "queued"})

    def test_all_idle_task_kinds_delete_without_campaign_models_or_credentials(self):
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        commands = WorkbenchCommands(workspace)
        self.interrupted_campaign()
        cases = [
            ("regular", "run-campaign", "failed"), ("regular", "prestudy-fields", "exited"),
            ("super", "run-super", "cancelled"), ("optimization", "run-optimization", "exited"),
            ("data_cognition", "cognition-data", "queued"), ("research_cognition", "cognition-research", "exited"),
            ("regular_plan", "plan-regular", "exited"), ("super_plan", "plan-super", "queued"),
            ("optimization_plan", "plan-optimization", "execution_unknown"),
        ]
        for i, (workflow, command, status) in enumerate(cases, 1):
            with self.subTest(workflow=workflow, command=command):
                task_id = f"{i:032x}"
                row = {"task_id": task_id, "launch_id": "f" * 32, "status": status,
                       "workflow": workflow, "active_workflow": workflow, "args": [command],
                       "created_at": "2026-12-18T02:00:00+00:00", "outcome": {"exit_code": 1}}
                self.tasks.save(row)
                summary, = workspace.snapshot(view="summary", page=1, q=task_id)["items"]
                self.assertTrue(summary["can_request_delete"])
                detail = workspace.queries().task_view(task_id, workspace.queue())
                self.assertIn("delete", detail["available_actions"])
                self.assertNotIn("delete", detail["action_tokens"])
                with patch.object(workspace, "open", side_effect=AssertionError("unexpected platform startup")):
                    code, receipt = commands.execute("/api/tasks", self.task_request(row), None)
                self.assertEqual((code, receipt), (200, {"deleted": task_id, "task_id": task_id}))
                self.assertFalse(self.tasks.directory(task_id).exists())
                self.assertTrue(self.campaign.is_file())

    def test_queued_removal_is_serialized_with_dispatch_and_keeps_queue_on_conflict(self):
        self.interrupted_campaign()
        self.supervisor.open(background=False)
        queued = self.supervisor.enqueue(self.tasks.load(self.task_id), ["run-campaign"], "regular")
        self.supervisor.admission.runtime.task_maintenance.side_effect = lambda _: nullcontext()
        self.supervisor.admission.runtime.closing.is_set.return_value = False
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        workspace.application = SimpleNamespace(supervisor=self.supervisor)
        commands = WorkbenchCommands(workspace)
        request = self.task_request(queued)
        with self.assertRaisesRegex(ValueError, "状态版本"):
            commands.execute("/api/tasks", {**request, "revision": "0"*64}, None)
        with SingleWriterLock(self.tasks.execution_lock(self.task_id)), self.assertRaises(WriterLockError):
            commands.execute("/api/tasks", request, None)
        self.assertEqual(self.supervisor.queue_snapshot()["waiting"], (self.task_id,))
        self.assertIn(self.task_id, self.supervisor.explicit_pending)
        self.assertEqual(commands.execute("/api/tasks", request, None)[0], 200)
        self.assertEqual(self.supervisor.queue_snapshot()["waiting"], ())
        self.assertNotIn(self.task_id, self.supervisor.explicit_pending)
        self.supervisor.dispatch_ready(background=False)
        self.supervisor.launcher.run.assert_not_called()
        self.assertFalse(self.tasks.exists(self.task_id))

    def test_lease_or_start_during_confirmation_blocks_deletion(self):
        row = self.interrupted_campaign()
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        commands = WorkbenchCommands(workspace)
        request = self.task_request(row)
        for lock in (self.lease, self.tasks.execution_lock(self.task_id)):
            with SingleWriterLock(lock):
                self.assertFalse(self.list_hint()["can_request_delete"])
                with self.assertRaisesRegex(ValueError, "运行"):
                    commands.execute("/api/tasks", request, None)
        for status in ("running", "recovering"):
            row["status"] = status
            self.tasks.save(row)
            with patch.object(workspace, "queue", return_value={"active": (self.task_id,), "waiting": (), "paused": False}):
                self.assertFalse(workspace.snapshot(view="summary", page=1)["items"][0]["can_request_delete"])
                self.assertNotIn("delete", action_projection(row, self.binding)["available_actions"])
                with self.assertRaisesRegex(ValueError, "状态版本"):
                    commands.execute("/api/tasks", request, None)
                with self.assertRaisesRegex(ValueError, "运行"):
                    commands.execute("/api/tasks", self.task_request(row), None)
            self.assertTrue(self.campaign.exists())

    def test_shared_task_deletion_does_not_follow_research_or_comparison_references(self):
        root = self.root / "adopted"
        source = root / "runs" / "shared.json"
        atomic_write_json(source, {"keep": True})
        binding = WorkspaceBinding(root, self.task_id, "shared", "super:historic", ("runs/shared.json",))
        WorkspaceRegistry(root).bind(binding)
        tasks = TaskRepository(root)
        row = {"task_id": self.task_id, "launch_id": "f" * 32, "workflow": "super", "status": "exited"}
        tasks.save(row)
        workspace = WorkbenchWorkspace(root=root, arguments=[], project=root)
        WorkbenchCommands(workspace).execute("/api/tasks", self.task_request(row), None)
        self.assertFalse(tasks.directory(self.task_id).exists())
        self.assertTrue(source.exists())

    def test_shared_unknown_marker_keeps_its_owner_without_a_runnable_task(self):
        root = self.root / "bound"
        source = root / "runs" / "original.json"
        atomic_write_json(source, {"keep": True})
        binding = WorkspaceBinding(root, self.task_id, "shared", "super:historic", ("runs/original.json",),
                                   (("case1", "run1"),))
        WorkspaceRegistry(root).bind(binding)
        marker = root / self.marker.relative_to(self.workspace)
        atomic_write_json(marker, json.loads(self.marker.read_text(encoding="utf-8")))
        tasks = TaskRepository(root)
        row = {"task_id": self.task_id, "launch_id": "d" * 32, "workflow": "super", "status": "exited"}
        tasks.save(row)
        workspace = WorkbenchWorkspace(root=root, arguments=[], project=root)
        WorkbenchCommands(workspace).execute("/api/tasks", self.task_request(row), None)
        ledger = SubmissionLedger(root / "state")
        pending, = ledger.pending("fixture")
        self.assertEqual(ledger.owner(*pending), self.task_id)
        self.assertEqual(tasks.list(), [])
        self.assertTrue(source.exists())

    def test_completed_receipt_does_not_leave_an_isolated_workspace_behind(self):
        row = self.interrupted_campaign()
        atomic_write_json(self.marker.with_name("one.progress.json"),
                          {"status": "COMPLETE", "request_sha256": "1" * 64})
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        WorkbenchCommands(workspace).execute("/api/tasks", self.task_request(row), None)
        self.assertFalse(self.tasks.directory(self.task_id).exists())

    def test_task_physical_purge_retry_is_bound_to_deleted_version(self):
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        commands = WorkbenchCommands(workspace)
        request = self.task_request(self.interrupted_campaign())
        with patch("alpha_research.state.deletion.shutil.rmtree", side_effect=PermissionError("busy file")):
            with self.assertRaises(PermissionError):
                commands.execute("/api/tasks", request, None)
        self.assertFalse(self.tasks.exists(self.task_id))
        with self.assertRaisesRegex(ValueError, "已删除"):
            commands.execute("/api/tasks", {**request, "revision": "0" * 64}, None)
        self.assertEqual(commands.execute("/api/tasks", request, None)[0], 200)
        self.assertFalse(list(self.root.glob(".delete-*")))

    def test_running_task_is_not_deleted(self):
        row = self.tasks.load(self.task_id)
        row["status"] = "running"
        self.tasks.save(row)
        with self.assertRaisesRegex(ValueError, "退出"):
            TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
        self.assertTrue(self.campaign.exists())

    def test_status_read_finishes_before_deleting_its_task_directory(self):
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        reading, release_reader, deleting, deleted = Event(), Event(), Event(), Event()
        failures = []

        def read_status(queue):
            with self.campaign.open("rb") as handle:
                reading.set()
                if not release_reader.wait(5):
                    raise TimeoutError("reader was not released")
                self.assertEqual(json.load(handle)["campaign_id"], self.campaign_id)
            return {"items": []}

        def read():
            try:
                workspace.snapshot()
            except Exception as exc:
                failures.append(exc)

        def delete():
            deleting.set()
            try:
                workspace.delete_research(self.campaign_id, self.task_id)
            except Exception as exc:
                failures.append(exc)
            finally:
                deleted.set()

        reader, writer = Thread(target=read, daemon=True), Thread(target=delete, daemon=True)
        with patch.object(QueryService, "task_list", side_effect=read_status):
            reader.start()
            try:
                self.assertTrue(reading.wait(5))
                writer.start()
                self.assertTrue(deleting.wait(5))
                self.assertFalse(deleted.wait(1), "Deletion must wait for the open status reader")
            finally:
                release_reader.set()
                reader.join(5)
                if writer.ident is not None:
                    writer.join(5)
        self.assertFalse(reader.is_alive())
        self.assertFalse(writer.is_alive())
        self.assertEqual(failures, [])
        self.assertFalse(self.tasks.directory(self.task_id).exists())

    def test_held_writer_prevents_deletion(self):
        with SingleWriterLock(self.tasks.execution_lock(self.task_id)):
            with self.assertRaises(WriterLockError):
                TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
        self.assertTrue(self.campaign.exists())

    def test_different_campaign_is_not_deleted(self):
        with self.assertRaises(ValueError):
            TaskMaintenance(self.tasks).delete_campaign(self.task_id, "f" * 32)
        self.assertTrue(self.campaign.exists())

    def test_unknown_unassigned_campaign_can_be_physically_deleted(self):
        try:
            CampaignRepository(self.workspace, ResearchRecordStore(self.workspace)).delete(self.campaign_id)
        except ValueError as exc:
            self.fail(f"Unassigned Campaign deletion must accept an unknown receipt: {exc}")
        self.assertFalse(self.campaign.exists())
        self.assertFalse(self.batch.exists())
        self.assertFalse(self.marker.exists())

    def test_cold_workbench_deletes_without_opening_platform_or_credentials(self):
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        with patch.object(workspace, "open", side_effect=AssertionError("No platform startup for deletion")):
            code, _ = research_action(workspace, {"action": "delete", "id": self.campaign_id,
                                                 "task_id": self.task_id}, None)
        self.assertEqual(code, 200)
        self.assertFalse(self.tasks.directory(self.task_id).exists())

    def test_delete_rejects_missing_task_identity_without_mutation(self):
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        with self.assertRaisesRegex(ValueError, "参数无效"):
            research_action(workspace, {"action": "delete", "id": self.campaign_id}, None)
        self.assertTrue(self.campaign.exists())

    def test_explicit_null_identity_deletes_only_the_unassigned_campaign(self):
        campaign = self.root / "state/research_v1_1/campaign_runs" / ("9" * 32 + ".json")
        atomic_write_json(campaign, {"campaign_id": "9" * 32, "status": "running"})
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        with patch.object(workspace, "open", side_effect=AssertionError("Deletion is local")):
            status, _ = research_action(workspace, {"action": "delete", "id": "9" * 32, "task_id": None}, None)
        self.assertEqual(status, 200)
        self.assertFalse(campaign.exists())
        self.assertTrue(self.campaign.exists())

    def test_runtime_reservation_blocks_deleting_an_exited_task(self):
        runtime = BrainAccountRuntime(self.root / "state", client=Mock())
        self.addCleanup(runtime.close)
        runtime.allocator.acquire(self.task_id, 1, timeout=0)
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root,
                                       transport=SimpleNamespace(account=runtime))
        with patch.object(workspace, "open", side_effect=AssertionError("No platform startup for deletion")):
            with self.assertRaisesRegex(ValueError, "运行|连接|槽位"):
                research_action(workspace, {"action": "delete", "id": self.campaign_id,
                                           "task_id": self.task_id}, None)
        self.assertTrue(self.campaign.exists())

    def test_draining_runtime_session_blocks_deletion_after_process_exit(self):
        runtime = BrainAccountRuntime(self.root / "state", client=Mock())
        self.addCleanup(runtime.close)
        runtime._sessions["draining"] = SimpleNamespace(binding=SimpleNamespace(task_id=self.task_id))
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root,
                                       transport=SimpleNamespace(account=runtime))
        try:
            with self.assertRaisesRegex(ValueError, "连接"):
                workspace.delete_research(self.campaign_id, self.task_id)
        finally:
            runtime._sessions.clear()
        self.assertTrue(self.campaign.exists())

    def test_second_campaign_prevents_whole_task_removal(self):
        other = self.campaign.with_name("d" * 32 + ".json")
        atomic_write_json(other, {"campaign_id": "d" * 32})
        TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
        self.assertTrue(self.tasks.directory(self.task_id).is_dir())
        self.assertTrue(other.is_file())
        self.assertFalse(self.campaign.exists())
        self.assertFalse(self.marker.exists())

    def test_long_paths_are_physically_removed(self):
        deep = self.batch / ("nested_" + "x" * 65) / ("nested_" + "y" * 65) / "evidence.json"
        atomic_write_json(deep, {"status": "OUTCOME_UNKNOWN"})
        self.assertGreater(len(str(deep)), 260)
        TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
        self.assertFalse(LocalFileSystem.path(deep).exists())
        self.assertFalse(self.tasks.directory(self.task_id).exists())

    def test_failed_physical_cleanup_can_be_retried_without_task_metadata(self):
        workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        request = {"action": "delete", "id": self.campaign_id, "task_id": self.task_id}
        with patch("alpha_research.state.deletion.shutil.rmtree", side_effect=PermissionError("busy file")):
            with self.assertRaises(PermissionError):
                research_action(workspace, request, None)
        self.assertFalse(self.tasks.directory(self.task_id).exists())
        code, _ = research_action(workspace, request, None)
        self.assertEqual(code, 200)
        self.assertFalse(list(self.root.glob(".delete-*")))

    def test_deletion_rejects_paths_outside_its_root(self):
        with self.assertRaises(ValueError):
            LocalDeletionTransaction(self.workspace, [self.root / "outside"])
        with self.assertRaises(ValueError):
            LocalDeletionTransaction(self.root, [self.root])

    def test_interrupted_move_resumes_from_durable_plan(self):
        first, second = self.root / "first.json", self.root / "second.json"
        atomic_write_json(first, {"first": True})
        atomic_write_json(second, {"second": True})
        code = '''
import os, sys
from pathlib import Path
from unittest.mock import patch
from alpha_research.state.deletion import LocalDeletionTransaction
root = Path(sys.argv[1])
rename = Path.rename
def interrupted(path, target):
    result = rename(path, target)
    os._exit(73)
with patch.object(Path, "rename", interrupted):
    LocalDeletionTransaction(root, [root / "first.json", root / "second.json"], key="crash").execute()
'''
        child = subprocess.run([sys.executable, "-c", code, str(self.root)], capture_output=True)
        self.assertEqual(child.returncode, 73, child.stderr.decode())
        self.assertTrue(LocalDeletionTransaction.finish_pending(self.root, "crash"))
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        self.assertFalse(list(self.root.glob(".delete-*")))

    def test_shared_cleanup_uses_origin_not_comparison_references(self):
        records = self.workspace / "state/research_v1_1"
        own, other = "1" * 32, "2" * 32
        own_row = {"candidate_id": own, "workflow": "regular", "candidate_ref": str(self.batch),
                   "source_ref": str(self.batch / "audit.json")}
        other_row = {"candidate_id": other, "workflow": "regular", "candidate_ref": str(self.batch) + "_other",
                     "source_ref": str(self.batch) + "_other/audit.json",
                     "evidence_refs": {"comparison": str(self.batch)}}
        for kind in ("candidate", "preferred"):
            atomic_write_json(records / kind / (own + ".json"), own_row)
            atomic_write_json(records / kind / (other + ".json"), other_row)
            atomic_write_json(records / "evaluation_history" / kind / own / "old.json", own_row)
            atomic_write_json(records / "evaluation_history" / kind / other / "old.json", other_row)
        CampaignRepository(self.workspace, ResearchRecordStore(self.workspace)).delete(self.campaign_id)
        for kind in ("candidate", "preferred"):
            self.assertTrue((records / kind / (other + ".json")).exists())
            self.assertTrue((records / "evaluation_history" / kind / other / "old.json").exists())
            self.assertFalse((records / kind / (own + ".json")).exists())
            self.assertFalse((records / "evaluation_history" / kind / own).exists())

    def test_shared_model_logs_and_corrections_remove_only_owned_rows(self):
        research = "regular:campaign:" + self.campaign_id
        log = self.workspace / "state/logs/model_log.jsonl"
        keep = b'{"research_id":"other","message":"keep exact bytes"}\r\n'
        log.write_bytes((json.dumps({"research_id": research}) + "\n").encode() + keep)
        correction = log.parent / "model_usage_corrections" / ("1" * 64 + ".json")
        backup = correction.with_name(correction.stem + ".original_ledger.json")
        atomic_write_json(correction, {"research_id": research})
        atomic_write_json(backup, {"research_id": research})
        CampaignRepository(self.workspace, ResearchRecordStore(self.workspace)).delete(self.campaign_id)
        self.assertEqual(log.read_bytes(), keep)
        self.assertFalse(correction.exists())
        self.assertFalse(backup.exists())

    def test_move_failure_rolls_back_all_previously_moved_files(self):
        first, second = self.root / "first.json", self.root / "second.json"
        atomic_write_json(first, {"first": True})
        atomic_write_json(second, {"second": True})
        saved = {p: p.read_bytes() for p in (first, second)}
        rename = Path.rename
        def fail_second(path, target):
            if LocalFileSystem.logical(path) == second:
                raise OSError("move failed")
            return rename(path, target)
        with patch.object(Path, "rename", autospec=True, side_effect=fail_second):
            with self.assertRaises(OSError):
                LocalDeletionTransaction(self.root, [first, second]).execute()
        self.assertEqual({p: p.read_bytes() for p in (first, second)}, saved)
        self.assertFalse(list(self.root.glob(".delete-*")))

    def test_shared_case_ledger_keeps_other_batches_and_alpha_states(self):
        case = self.workspace / "runs/cases/case.json"
        other = str(self.batch) + "_other"
        atomic_write_json(case, {"batches": [
            {"batch": str(self.batch), "alpha_ids": ["A"]},
            {"batch": other, "alpha_ids": ["B"]}],
            "contenders": {"A": {"batch": str(self.batch)}, "B": {"batch": other}}})
        alpha_states = self.workspace / "runs/alpha_states.json"
        atomic_write_json(alpha_states, {"A": {"status": "pending"}, "B": {"status": "pass"}})
        CampaignRepository(self.workspace, ResearchRecordStore(self.workspace)).delete(self.campaign_id)
        row = json.loads(case.read_text())
        self.assertEqual([x["batch"] for x in row["batches"]], [other])
        self.assertEqual(set(row["contenders"]), {"B"})
        self.assertEqual(set(json.loads(alpha_states.read_text())), {"B"})

    def test_dataset_optimization_files_are_deleted_but_independent_run_survives(self):
        run, branch, source, other = "3" * 32, "4" * 32, "5" * 32, "6" * 32
        records = self.workspace / "state/research_v1_1"
        atomic_write_json(self.campaign.parent / "dataset_reviews" / self.campaign_id / "dataset/review.json",
                          {"optimization_run_id": run})
        for kind, identity in (("optimization_run", run), ("candidate_branch", branch)):
            atomic_write_json(records / kind / (identity + ".json"), {
                "run_id": run, "branch_id": branch, "source_id": source, "research_id": "optimization:" + run})
        atomic_write_json(records / "optimization_source" / (source + ".json"), {"source_id": source})
        snapshot = records / "optimization/snapshots" / (source + ".json")
        atomic_write_json(snapshot, {"alpha_id": "A"})
        intent = records / "optimization" / (run + "_simulation_intent.json")
        atomic_write_json(intent, {"status": "OUTCOME_UNKNOWN"})
        independent = records / "optimization_run" / (other + ".json")
        atomic_write_json(independent, {"run_id": other, "research_id": "optimization:" + other})
        TaskMaintenance(self.tasks).delete_campaign(self.task_id, self.campaign_id)
        self.assertTrue(independent.exists())
        self.assertFalse(snapshot.exists())
        self.assertFalse(intent.exists())
        self.assertFalse((records / "candidate_branch" / (branch + ".json")).exists())

    def test_shared_binding_removes_task_metadata_and_preserves_other_research(self):
        root = self.root / "shared"
        campaign = root / "state/research_v1_1/campaign_runs" / (self.campaign_id + ".json")
        atomic_write_json(campaign, {"campaign_id": self.campaign_id})
        other = campaign.with_name("d" * 32 + ".json")
        atomic_write_json(other, {"campaign_id": "d" * 32})
        binding = WorkspaceBinding(root, self.task_id, "shared", "regular:campaign:" + self.campaign_id,
                                   (campaign.relative_to(root).as_posix(),))
        WorkspaceRegistry(root).bind(binding)
        tasks = TaskRepository(root)
        tasks.save({"task_id": self.task_id, "launch_id": "b" * 32, "status": "exited"})
        TaskMaintenance(tasks).delete_campaign(self.task_id, self.campaign_id)
        self.assertFalse(tasks.directory(self.task_id).exists())
        self.assertFalse(campaign.exists())
        self.assertTrue(other.exists())

    def test_cleanup_retry_preserves_new_writes_from_another_research(self):
        log = self.root / "model_log.jsonl"
        log.write_bytes(b'{"research_id":"removed"}\n{"research_id":"kept"}\n')
        kept = b'{"research_id":"kept"}\n'
        transaction = LocalDeletionTransaction(self.root, [], key="mixed", replacements={log: kept})
        with patch.object(LocalDeletionTransaction, "_publish", side_effect=PermissionError("busy")):
            with self.assertRaises(PermissionError):
                transaction.execute()
        new = b'{"research_id":"new"}\n'
        log.write_bytes(new)
        with self.assertRaisesRegex(ValueError, "变化|写入"):
            LocalDeletionTransaction.finish_pending(self.root, "mixed")
        self.assertEqual(log.read_bytes(), new)

    def test_role_scoped_codex_threads_are_removed(self):
        research = "regular:campaign:" + self.campaign_id
        role = "research_lead"
        digest = hashlib.sha256((research + ":role:" + role).encode()).hexdigest()
        thread = self.workspace / "state/codex_threads" / digest
        atomic_write_json(thread / "thread.json", {"status": "bound", "thread_id": "fixture"})
        atomic_write_json(thread / "usage/ledger.json", {"count": 12})
        atomic_write_json(self.workspace / "state/logs/model_calls/1.record.json",
                          {"research_id": research, "agent_role": role})
        CampaignRepository(self.workspace, ResearchRecordStore(self.workspace)).delete(self.campaign_id)
        self.assertFalse(thread.exists())

    def test_owned_recovery_journals_are_removed_without_following_comparisons(self):
        journals = RecoveryJournalRepository(self.workspace)
        own = journals.path_for("regular", self.batch)
        other = journals.path_for("regular", str(self.batch) + "_other")
        journals.save(own, {"workflow": "regular", "target_ref": str(self.batch), "status": "BLOCKED"})
        journals.save(other, {"workflow": "regular", "target_ref": str(self.batch) + "_other",
                              "status": "BLOCKED", "comparison_ref": str(self.batch)})
        receipt = journals.root / "tasks" / (self.task_id + ".json")
        manual = journals.root / "manual" / own.name
        for path in (receipt, manual):
            atomic_write_json(path, {"workflow": "regular", "target_ref": str(self.batch),
                                    "task_id": self.task_id, "recovery_journal_ref": str(own)})
        CampaignRepository(self.workspace, ResearchRecordStore(self.workspace)).delete(self.campaign_id)
        self.assertFalse(own.exists())
        self.assertFalse(receipt.exists())
        self.assertFalse(manual.exists())
        self.assertTrue(other.exists())


if __name__ == "__main__":
    unittest.main()
