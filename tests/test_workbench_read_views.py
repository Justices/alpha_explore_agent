from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import unittest

from alpha_research.application.queries.service import (
    QueryService,
    _ambiguous_campaign_owner,
    _attach_campaign_owner,
)


class WorkbenchReadViewsTests(unittest.TestCase):
    def test_campaign_owner_projection_fails_closed_when_ownership_is_ambiguous(self):
        source = {"campaign_id": "C", "task_id": "stale", "status": "running",
                  "resumable": True, "can_enable_continuation": True}
        result = _ambiguous_campaign_owner(source)
        self.assertEqual(result["status"], "ownership_ambiguous")
        self.assertNotIn("task_id", result)
        self.assertFalse(result["resumable"])
        self.assertFalse(result["can_enable_continuation"])

    def test_campaign_owner_projection_uses_task_model_snapshot_and_contract(self):
        task = {"task_id": "task-1", "models": {"lead": "codex", "executor": "deepseek"}}
        with patch("alpha_research.application.queries.service.current_research_contract", return_value=True):
            result = _attach_campaign_owner({"campaign_id": "C"}, task)
        self.assertEqual(result["task_id"], "task-1")
        self.assertEqual(result["models"], {"lead": "codex", "executor": "deepseek"})
        self.assertTrue(result["contract_compatible"])

    def test_task_query_rejects_mismatched_preloaded_identity(self):
        service = QueryService(root=".", tasks=Mock())
        binding = Mock(task_id="task-1")
        with self.assertRaisesRegex(ValueError, "binding identity mismatch"):
            service.task("task-1", task_record={"task_id": "task-2"}, binding=binding)

    def test_policy_view_does_not_read_any_task_or_pool_history(self):
        with TemporaryDirectory() as directory:
            service = QueryService(root=directory)
            service.workspace_report = Mock(side_effect=AssertionError("full status requested"))
            policy = service.workspace_view("policy")
            self.assertEqual(set(policy), {"qualification_policy"})
            self.assertEqual(policy["qualification_policy"]["status"], "available")

    def test_overview_uses_bounded_readers_and_omits_full_pool(self):
        service = QueryService(root=".")
        service.campaign_history = Mock(return_value={"items": [{"campaign_id": "C", "status": "running", "subtasks": ["huge"]}], "total": 400})
        service.runtime_history = Mock(return_value={"items": [{"kind": "super_runs", "record": {"id": "S", "status": "done", "details": "huge"}}], "total": 300})
        service.evaluation_history = Mock(return_value={"rows": [{"alpha_id": "A", "status": "pending", "metrics": {"sharpe": 1}}], "total": 500})
        bindings = []
        with patch("alpha_research.application.queries.service.workspace_bindings", return_value=bindings) as binding_reader, \
             patch("alpha_research.application.queries.service.workspace_pool", return_value={"status": "available", "entries": [{"large": True}], "alpha_count": 600, "candidate_count": 2, "preferred_count": 1}) as pool_reader:
            view = service.workspace_view("overview")
        binding_reader.assert_called_once_with(service.tasks)
        pool_reader.assert_called_once_with(service.root, service.tasks, bindings=bindings)
        self.assertEqual(view["global_alpha_pool"]["alpha_count"], 600)
        self.assertNotIn("entries", view["global_alpha_pool"])
        self.assertNotIn("subtasks", view["campaigns"][0])
        self.assertNotIn("details", view["super_runs"][0])
        self.assertNotIn("metrics", view["candidate_evaluations"][0])
        service.campaign_history.assert_called_once_with(page_size=20, bindings=[])
        service.runtime_history.assert_called_once_with(page_size=20, bindings=[])
        service.evaluation_history.assert_called_once_with(kind="candidate", page_size=20, bindings=[])

    def test_workspace_report_uses_shared_bindings_and_marks_ambiguous_campaign(self):
        tasks = Mock()
        task_a = {"task_id": "task-a", "models": {"lead": "codex", "executor": "ds"}}
        task_b = {"task_id": "task-b", "models": {"lead": "claude", "executor": "glm"}}
        binding_a = Mock(layout="shared")
        binding_b = Mock(layout="shared")
        binding_a.includes_record.return_value = True
        binding_b.includes_record.return_value = True
        bindings = [(task_a, binding_a), (task_b, binding_b)]
        service = QueryService(root=".", tasks=tasks)
        service.research = Mock(return_value={
            "campaigns": [{"campaign_id": "C", "task_id": "stale", "status": "running",
                           "resumable": True, "can_enable_continuation": True}],
            "global_alpha_pool": {"status": "available", "entries": []},
            "candidates": [], "preferred": [], "super_runs": [{"id": "native", "task_id": "stale"}],
            "candidate_branches": [], "optimization_sources": [],
        })
        with patch("alpha_research.application.queries.service.workspace_bindings",
                   return_value=bindings) as reader, \
             patch("alpha_research.application.queries.service.merge_pool_entries",
                   side_effect=lambda pool: pool):
            report = service.workspace_report()
        reader.assert_called_once_with(tasks)
        tasks.load.assert_not_called()
        campaign = report["campaigns"][0]
        self.assertEqual(campaign["status"], "ownership_ambiguous")
        self.assertNotIn("task_id", campaign)
        self.assertFalse(campaign["resumable"])
        self.assertFalse(campaign["can_enable_continuation"])
        native = report["super_runs"][0]
        self.assertTrue(native["ownership_ambiguous"])
        self.assertFalse(native["contract_compatible"])
        self.assertNotIn("task_id", native)

    def test_native_history_ambiguous_owner_discards_stale_identity(self):
        from alpha_research.application.queries.workspace_records import workspace_records_many
        binding_a = Mock(layout="shared")
        binding_b = Mock(layout="shared")
        binding_a.includes_record.return_value = True
        binding_b.includes_record.return_value = True
        bindings = [({"task_id": "a"}, binding_a), ({"task_id": "b"}, binding_b)]
        row = {"id": "native", "task_id": "stale", "contract_compatible": True}
        with patch("alpha_research.application.queries.workspace_records.record_summaries", return_value=[row]):
            result = workspace_records_many(".", None, "policy", ("super_run",),
                                            bind_contract=True, bindings=bindings)["super_run"][0]
        self.assertTrue(result["ownership_ambiguous"])
        self.assertFalse(result["contract_compatible"])
        self.assertNotIn("task_id", result)
        self.assertEqual(row["task_id"], "stale")

    def test_runtime_history_reads_beyond_old_per_root_window(self):
        service = QueryService(root=".")
        rows = [{"id": f"run-{i:03d}", "updated_at": f"{i:03d}"} for i in range(205)]
        with patch("alpha_research.application.queries.runtime_history.workspace_records_many", return_value={"super_run": rows}) as reader:
            result = service.runtime_history(kind="super_runs", page=11)
        self.assertEqual(result["total"], 205)
        self.assertEqual(len(result["items"]), 5)
        self.assertEqual(result["items"][-1]["record"]["id"], "run-000")
        self.assertTrue(reader.call_args.kwargs["bind_contract"])

    def test_unfiltered_task_page_observes_only_rows_on_the_requested_page(self):
        tasks = Mock()
        tasks.list.return_value = [
            {"task_id": f"task-{index:03d}", "workflow": "regular", "status": "exited",
             "created_at": f"2026-12-15T00:{index:02d}:00Z", "launch_id": None}
            for index in range(41)
        ]
        service = QueryService(root=".", tasks=tasks)
        service.observed_task = Mock(side_effect=lambda row, active, binding=None: {**row, "observed": True})
        service.capacity = Mock(return_value={
            "scheduler": {"allocations": {}, "reserved": 0, "limit": 8, "effective_available": 8},
            "platform": {"pending": 0, "by_task": {}},
        })
        service.expression_queue = Mock(return_value=[])
        service.native_simulations = Mock(return_value={})
        with patch("alpha_research.application.queries.service.current_research_contract", return_value=True):
            page = service.task_list({"active": (), "waiting": (), "paused": False},
                                     page=2, page_size=20)
        self.assertEqual(page["total"], 41)
        self.assertEqual(page["page"], 2)
        self.assertEqual(len(page["items"]), 20)
        self.assertEqual(service.observed_task.call_count, 20)
        self.assertEqual(page["items"][0]["task_id"], "task-020")
        self.assertTrue(all(row["observed"] for row in page["items"]))
        tasks.list.assert_called_once_with()
