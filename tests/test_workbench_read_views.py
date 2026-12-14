from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import unittest

from alpha_research.application.queries.service import QueryService


class WorkbenchReadViewsTests(unittest.TestCase):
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
        with patch("alpha_research.application.queries.service.workspace_pool", return_value={"status": "available", "entries": [{"large": True}], "alpha_count": 600, "candidate_count": 2, "preferred_count": 1}):
            view = service.workspace_view("overview")
        self.assertEqual(view["global_alpha_pool"]["alpha_count"], 600)
        self.assertNotIn("entries", view["global_alpha_pool"])
        self.assertNotIn("subtasks", view["campaigns"][0])
        self.assertNotIn("details", view["super_runs"][0])
        self.assertNotIn("metrics", view["candidate_evaluations"][0])
        service.campaign_history.assert_called_once_with(page_size=20)
        service.runtime_history.assert_called_once_with(page_size=20)
        service.evaluation_history.assert_called_once_with(kind="candidate", page_size=20)

    def test_runtime_history_reads_beyond_old_per_root_window(self):
        service = QueryService(root=".")
        rows = [{"id": f"run-{i:03d}", "updated_at": f"{i:03d}"} for i in range(205)]
        with patch("alpha_research.application.queries.runtime_history.workspace_records", return_value=rows) as reader:
            result = service.runtime_history(kind="super_runs", page=11)
        self.assertEqual(result["total"], 205)
        self.assertEqual(len(result["items"]), 5)
        self.assertEqual(result["items"][-1]["record"]["id"], "run-000")
        self.assertTrue(reader.call_args.kwargs["bind_contract"])
