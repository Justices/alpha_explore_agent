"""Mock-only integration contract for existing V1.1 workflow dispatch."""
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.application.control.offline import MockWorkflowAdapter


class FakeGateway:
    is_offline_mock = True


class UnsafeGateway:
    pass


class WorkflowAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.calls = []

    def _adapter(self, output):
        def fake_dispatch(command, args, *, execution_context=None):
            self.calls.append((command, args.objective, args.alpha_id,
                               args.max_batches))
            return output
        return MockWorkflowAdapter(self.root, DEFAULT_CONFIG, FakeGateway(),
                                   object(), executor=SimpleNamespace(execute=fake_dispatch))

    def test_actual_dispatch_routes_existing_executor_functions(self):
        # Exercise real entrypoints.dispatch, not a replacement dispatcher.
        outputs = {
            "regular": {"status": "budget_complete", "completed": [
                {"alpha_ids": ["A1"], "candidate_status": {"A1": "EVIDENCE_PENDING"},}],},
            "super": {"candidate_id": "C1", "candidate_status": "EVIDENCE_PENDING",
                      "preferred_status": "PENDING_PREFERRED",
                      "candidate_ref": "c.json", "preferred_ref": "p.json",},
            "optimization": {"candidate_id": "C2", "candidate_status": "EVIDENCE_PENDING",
                             "preferred_status": "PENDING_PREFERRED",
                             "candidate_ref": "c2.json", "preferred_ref": "p2.json",},
        }
        functions = {
            "regular": "alpha_research.workflows.regular.campaign.execution.CampaignExecution.execute",
            "super": "alpha_research.workflows.super_alpha.run.SuperRunRunner.execute",
            "optimization": "alpha_research.workflows.optimization.run.OptimizationRunRunner.execute",
        }
        for workflow in outputs:
            with self.subTest(workflow=workflow):
                agent = type("Agent", (), {"model": type("Model", (), {"is_offline_mock": True})()},)()
                agent.runs_root, agent.stop_flag = self.root / "runs", None
                agent.simulation_slots = 1
                agent.batches = agent.dataset_reviews = None
                adapter = MockWorkflowAdapter(self.root, DEFAULT_CONFIG,
                                              FakeGateway(), agent)
                request = {"objective": "offline", "region": "GLB", "delay": 1}
                if workflow == "optimization":
                    request["alpha_id"] = "SOURCE"
                with patch(functions[workflow],
                           return_value=outputs[workflow]) as mocked:
                    result = adapter.run(workflow, "execute", request, {})
                    if workflow == "regular":
                        self.assertEqual(result, outputs[workflow])
                    else:
                        for key, value in outputs[workflow].items():
                            self.assertEqual(result[key], value)
                        self.assertEqual(result["iterations_completed"], 1)
                        self.assertEqual(result["iteration_budget"]["limit"], 1)
                        self.assertEqual(result["iteration_budget"]["used"], 1)
                        self.assertEqual(result["iteration_results"], [outputs[workflow]])
                    mocked.assert_called_once()
                    if workflow == "regular":
                        self.assertEqual(mocked.call_args.kwargs["max_batches"], 1)
                    if workflow == "optimization":
                        self.assertEqual(mocked.call_args.kwargs["alpha_id"], "SOURCE")

    def test_real_dispatch_rejects_unmarked_model(self):
        agent = type("Agent", (), {"model": object()})()
        agent.runs_root, agent.stop_flag = self.root / "runs", None
        agent.simulation_slots = 1
        agent.batches = agent.dataset_reviews = None
        with self.assertRaisesRegex(ResearchControlError, "mock model"):
            MockWorkflowAdapter(self.root, DEFAULT_CONFIG, FakeGateway(), agent)

    def test_rejects_gateway_without_offline_marker(self):
        with self.assertRaises(ResearchControlError):
            MockWorkflowAdapter(self.root, DEFAULT_CONFIG, UnsafeGateway(), object())

    def test_three_workflow_routing_and_no_second_qualification(self):
        cases = (
            ("regular", {"status": "budget_complete", "completed": [
                {"alpha_ids": ["A1"], "candidate_status": {"A1": "CANDIDATE"}}],},
             "run-campaign",),
            ("super", {"candidate_id": "c1", "candidate_status": "CANDIDATE",
                       "preferred_status": "PREFERRED", "candidate_ref": "candidate.json",
                       "preferred_ref": "preferred.json",}, "run-super",),
            ("optimization", {"candidate_id": "c2", "candidate_status": "EVIDENCE_PENDING",
                              "preferred_status": "PENDING_PREFERRED",
                              "candidate_ref": "candidate2.json",
                              "preferred_ref": "preferred2.json",}, "run-optimization",),
        )
        for workflow, output, expected_command in cases:
            with self.subTest(workflow=workflow):
                self.calls.clear()
                adapter = self._adapter(output)
                runner = ControlTaskService(self.root, adapter=adapter)
                request = {"objective": "offline", "region": "GLB", "delay": 1}
                if workflow == "optimization":
                    request["alpha_id"] = "source-id"
                task = runner.create(workflow, request)
                done = runner.execute(task["task_id"])
                self.assertEqual(done["status"], "COMPLETED")
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(self.calls[0][0], expected_command)
                self.assertEqual(self.calls[0][3], 1)
                self.assertIn("qualification", done["result"])
                self.assertIn("pool", done["result"])
                self.assertEqual(runner.resume(task["task_id"]), done)
                self.assertEqual(len(self.calls), 1)

    def test_empty_regular_campaign_blocks_without_replay(self):
        adapter = self._adapter({"status": "unresolved", "completed": []})
        runner = ControlTaskService(self.root, adapter=adapter)
        task = runner.create("regular", {"objective": "offline", "region": "GLB", "delay": 1})
        blocked = runner.execute(task["task_id"])
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertEqual(blocked["steps"]["execute"], "DONE")
        self.assertEqual(blocked["steps"]["qualify"], "RUNNING")
        self.assertEqual(len(self.calls), 1)
        with self.assertRaises(ResearchControlError):
            runner.resume(task["task_id"])
        self.assertEqual(len(self.calls), 1)

    def test_missing_qualification_blocks_without_reexecution(self):
        adapter = self._adapter({"status": "unresolved"})
        runner = ControlTaskService(self.root, adapter=adapter)
        task = runner.create("super", {"objective": "offline", "region": "GLB", "delay": 1})
        blocked = runner.execute(task["task_id"])
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertEqual(blocked["steps"]["execute"], "DONE")
        self.assertEqual(blocked["steps"]["qualify"], "RUNNING")
        self.assertEqual(len(self.calls), 1)
        with self.assertRaises(ResearchControlError):
            runner.resume(task["task_id"])
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
