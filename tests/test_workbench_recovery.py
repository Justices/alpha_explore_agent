"""R03/R07/R08/R11/R12/R18. Workbench permissions and receipt-only boundaries."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from alpha_research.application.task_actions import required_roles
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.domain.task_execution import TaskStorageError
from tests.audit_case import AuditCase
from workbench.application.commands import WorkbenchCommands
from workbench.application.database_views import DatabaseViews, task_view
from workbench.application.database_directory import DatabaseDirectory
from workbench.http.errors import database_failure


class WorkbenchRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.reader = Mock()
        self.roles = {"TASK_READ"}
        self.views = DatabaseViews(SimpleNamespace(reader=self.reader, permits=self.roles.__contains__))
        self.task = "a" * 32
        self.operation = "b" * 32
        self.path = f"/api/tasks/{self.task}/dispositions/{self.operation}"

    def test_receipt_reads_never_settle_and_deleted_tasks_are_redacted(self):
        self.reader.disposition.return_value = dict(operation_id=self.operation, task_id=self.task,
            current_batch={"batch_status": "pending"}, pending_settlement="SETTLEMENT_REQUIRED")
        self.assertEqual(self.views.query(self.path, {})["available_actions"], [])
        self.roles.add("DISPOSITION")
        self.assertEqual(self.views.query(self.path, {})["available_actions"], [])
        self.roles.add("SUPERVISOR")
        self.assertEqual(self.views.query(self.path, {})["available_actions"], ["settle_batch"])
        self.reader.disposition.return_value["pending_settlement"] = "EVIDENCE_UNAVAILABLE"
        self.assertEqual(self.views.query(self.path, {})["available_actions"], [])
        deleted = dict(operation_id=self.operation, status="DELETED")
        self.reader.disposition.return_value = deleted
        self.assertEqual(self.views.query(self.path, {}), deleted)
        self.reader.disposition.assert_called_with(self.task, self.operation)
        self.assertEqual({name for name, _, _ in self.reader.method_calls}, {"disposition"})

    def test_observation_and_explicit_settlement_do_not_open_or_dispatch_the_application(self):
        workspace = Mock()
        commands = WorkbenchCommands(workspace)
        request = dict(task_id=self.task, action="settle_batch", operation_id=self.operation)
        code, _ = commands.execute("/api/tasks", request, None)
        self.assertEqual(code, 200)
        with self.assertRaises(ValueError):
            commands.execute("/api/tasks", dict(request, target="other"), None)
        workspace.dispositions.return_value.settle_batch.assert_called_once_with(self.task, self.operation)
        workspace.dispositions.return_value.dispose.assert_not_called()
        commands.execute("/api/research", dict(task_id=self.task, action="reconcile",
                                                revision="revision", launch_id="launch"), None)
        workspace.observer.return_value.reconcile.assert_called_once_with(self.task, revision="revision",
                                                                          launch_id="launch")
        workspace.open.assert_not_called()

    def test_old_disposition_number_is_preserved_for_lookup_and_explicit_settlement(self):
        workspace = Mock()
        for number in ("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "legacy / #123"):
            self.reader.disposition.return_value = dict(operation_id=number, task_id=self.task,
                current_batch={"reason": "OTHER_GROUP_OPEN"}, pending_settlement="OTHER_GROUP_OPEN")
            path = f"/api/tasks/{self.task}/dispositions"
            result = (self.views.query(path + "/" + number, {}) if "/" not in number
                      else self.views.query(path, {"operation_id": number}))
            self.assertEqual(result["current_batch"]["reason"], "OTHER_GROUP_OPEN")
            self.assertEqual(result["available_actions"], [])
            self.reader.disposition.assert_called_with(self.task, number)
            WorkbenchCommands(workspace).execute("/api/tasks", dict(
                task_id=self.task, operation_id=number, action="settle_batch"), None)
            workspace.dispositions.return_value.settle_batch.assert_called_with(self.task, number)
        workspace.open.assert_not_called()

    def test_completed_task_can_inspect_late_attempt_conflict_without_execution(self):
        conflict = dict(conflict_id="receipt", attempt_id="prior", launch_id="old")
        task = dict(task_id=self.task, contract_compatible=True, status="completed", mode="campaign",
                    action_launch_id="current", action_revision="rev", available_actions=[])
        self.views.task = Mock(return_value=task)
        progress = dict(status="pending", matched_count=None, reason_code="GOAL_SNAPSHOT_UNAVAILABLE")
        self.reader.detail.return_value = dict(launch_id="current", revision="rev", status="completed",
                                               closed_at="now", goal_progress=progress)
        self.reader.recovery.return_value = dict(targets=[
            dict(unit_id="group", attempt_id="latest", allowed_actions=["reconcile"], transport_conflicts=[conflict]),
            dict(unit_id="other", allowed_actions=["abandon_group"])], recovery_actions=[dict(action="batch")])
        self.roles.update({"OBSERVER", "SUPERVISOR", "DISPOSITION"})
        result = self.views.query(f"/api/tasks/{self.task}/detail", {"view": "overview"})
        self.reader.detail.assert_called_once_with(self.task)
        self.assertEqual(result["goal_progress"], progress)
        target, = result["targets"]
        self.assertEqual(target["transport_conflicts"], [conflict])
        self.assertEqual((target["allowed_actions"], result["available_actions"], result["recovery_actions"]), ([], [], []))
        self.reader.browser_page.assert_not_called()

    def test_task_and_summary_collections_check_independent_versions_in_both_directions(self):
        self.views.task = Mock(return_value=dict(contract_compatible=False, research_id="r", request={}))
        def browse(area, task_id, ref, options):
            return dict(page_version=area, page=options["page"], page_size=options["page_size"], items=[])
        self.reader.browser_page.side_effect = browse
        for path, first, second, area in ((f"/api/tasks/{self.task}/detail", "batches", "datasets", "subtasks"),
                                           ("/api/research-summary", "research_attempts", "dataset_reviews", "reviews")):
            params = {"id": "r", first+"_page": 2, first+"_page_size": 10, first+"_page_version": "batches",
                      second+"_page": 4, second+"_page_size": 25, second+"_page_version": area}
            result = self.views.query(path, params)
            self.assertEqual(result[first+"_page"], dict(page=2, page_size=10, page_version="batches"))
            self.assertEqual(result[second+"_page"], dict(page=4, page_size=25, page_version=area))
            for changed in (first, second):
                with self.assertRaisesRegex(TaskStorageError, "PAGE_CHANGED"):
                    self.views.query(path, {**params, changed+"_page_version": "old"})

    def test_merged_catalog_version_covers_off_page_universes_and_ignores_search(self):
        directory = DatabaseDirectory(Mock(), None)
        directory.settings = Mock(return_value=dict(scopes=[dict(region="USA", delay=1, universes=["ONE", "TWO"])]))
        documents = {k: dict(metadata=dict(fetched_at="t"), rows=[dict(id=k)]) for k in ("ONE", "TWO")}
        directory.document = lambda key, refresh: documents[key.universe]
        def query(**params):
            return directory.query("/api/catalog/datasets", dict(region="USA", delay=1, direction="asc", page_size=1, **params))
        first = query(page=1)
        second = query(page=2)
        self.assertEqual(first["catalog_version"], second["catalog_version"])
        filtered = query(page=1, q="TWO")
        self.assertEqual(first["catalog_version"], filtered["catalog_version"])
        self.assertEqual((len(first["datasets"]), filtered["total"], filtered["catalog_count"]), (1, 1, 2))
        self.assertEqual([r["id"] for r in second["datasets"]], ["TWO"])
        documents["ONE"]["rows"][0]["name"] = "new"
        self.assertNotEqual(first["catalog_version"], query(page=2)["catalog_version"])

    def test_roles_filter_every_action_and_do_not_expand_one_member_to_others(self):
        tag = dict(action="batch", target=dict(steps=["tag"], groups=[dict(members=[{"member_no": 1}])]))
        whole = dict(action="batch", target=dict(steps=["reconcile", "tag", "review", "settle"]))
        self.roles.update({"SUPERVISOR", "TAGS"})
        task = dict(mode="campaign", available_actions=[])
        self.views.recovery(task, dict(targets=[], recovery_actions=[tag, whole]))
        self.assertEqual(task["recovery_actions"], [tag])
        self.assertNotIn("action_target", task)
        self.assertNotIn("batch", task["available_actions"])
        self.assertNotIn("DISPATCH", required_roles("batch", tag["target"]))
        self.assertFalse(self.views.permits("batch", {"steps": ["review"]}))
        self.roles.add("REVIEW")
        self.assertTrue(self.views.permits("batch", {"steps": ["review"]}))
        self.assertFalse(self.views.permits("attribute"))
        self.roles.update({"MODEL", "DISPATCH"})
        self.assertTrue(self.views.permits("attribute"))
        self.assertFalse(self.views.permits("continue"))
        self.assertFalse(self.views.permits("reconcile"))
        self.assertTrue(self.views.permits("reconcile", mode="profile"))

    def test_queue_control_requires_supervision_and_legacy_tasks_explain_why_they_are_blocked(self):
        self.reader.capacity.return_value = dict(reconciled=True, occupied=0, stop_requested=False, queue_paused=True)
        self.roles.add("CONTROL")
        self.assertEqual(self.views.slots()["available_actions"], [])
        self.roles.add("SUPERVISOR")
        self.assertCountEqual(self.views.slots()["available_actions"], ["resume-queue", "check-queue"])
        self.roles.remove("CONTROL")
        self.assertEqual(self.views.slots()["available_actions"], ["check-queue"])
        row = dict(mode="campaign", status="queued", launch_status="queued", stop_requested_at=None,
                   contract_version=RESEARCH_CONTRACT_VERSION, queue_eligible=False, can_delete=False,
                   launch_id="launch", revision="rev", region="USA", source_alpha_id=None, pending_groups=0,
                   slots=1, reason=None)
        self.assertTrue(task_view(row, self.views.permits)["queue_blocked_reason"])
        row.update(status="unresolved", launch_status="exited", queue_eligible=None,
                   allowed_commands=["attribution", "continue", "resume", "intent"])
        self.roles.update({"RUNTIME", "DISPATCH", "MODEL"})
        self.assertEqual(task_view(row, self.views.permits)["available_actions"], ["attribute"])
        self.roles.update({"REVIEW", "READ", "TAGS"})
        self.assertCountEqual(task_view(row, self.views.permits)["available_actions"],
                              ["attribute", "continue", "resume"])

    def test_explicit_outcomes_do_not_disclose_raw_database_diagnostics(self):
        for code, expected in (("OPERATION_NOT_FOUND", 404), ("TASK_NOT_FOUND", 404),
                               ("EVIDENCE_UNAVAILABLE", 409), ("TARGET_CHANGED", 409),
                               ("TRANSPORT_CONFLICT", 409), ("COMMIT_UNKNOWN", 503),
                               ("RECOVERY_AUTHORIZATION_REQUIRED", 428), ("RECOVERY_TARGET_CHANGED", 409)):
            with self.subTest(code=code):
                status, payload = database_failure(TaskStorageError(code, "P0002", conflict_id="original"))
                self.assertEqual((status, payload["code"]), (expected, code))
                self.assertNotIn("P0002", str(payload))
                self.assertEqual(payload.get("conflict_id"), "original" if code == "TRANSPORT_CONFLICT" else None)


class WorkbenchReviewHistoryTests(AuditCase):
    def test_alpha_page_version_changes_after_review_and_manual_revision(self):
        self.observed()
        self.assess(checked=True)
        db = SimpleNamespace(reader=self.reader, read=Mock(return_value=({"cases": [], "alphas": []}, "one")))
        views = DatabaseViews(db)
        path = "/api/alpha-results"
        agent, manual = (views.query(path, {"source": source}) for source in ("agent", "manual"))
        self.assess(correlations={"prod": .98, "self": .3}, checked=True)
        db.read.return_value = ({"cases": [], "alphas": []}, "two")
        for source, page in (("agent", agent), ("manual", manual)):
            self.assertEqual(len(page["page_version"]), 64)
            with self.assertRaisesRegex(TaskStorageError, "PAGE_CHANGED"):
                views.query(path, {"source": source, "page": "2", "page_version": page["page_version"]})

    def test_history_keeps_original_assessment_and_current_effective_result_separate(self):
        self.observed()
        original = self.assess(checked=True)
        latest = self.assess(correlations={"prod": .98, "self": .3}, checked=True)
        views = DatabaseViews(SimpleNamespace(reader=self.reader))
        rows = views.query("/api/evaluations", {"kind": "candidate", "task_id": self.task["task_id"]})["rows"]
        self.assertEqual(len(rows), 2)
        prior, = [r for r in rows if r["id"] == original["review_id"]]
        self.assertEqual((prior["recorded_candidate"], prior["current_candidate_status"]),
                         ("CANDIDATE", "CORR_REJECTED"))
        self.assertEqual(prior["current_review_id"], latest["review_id"])
        self.assertFalse(prior["qualified"])
        self.assertEqual(prior["evidence_sha256"], original["evidence_sha"])
        self.assertEqual(prior["policy_sha256"], original["policy_sha"])
        self.assertEqual(prior["candidate_ref"], self.result_id)
