"""P7 workflow acceptance contracts; entirely offline fixtures."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from alpha_research.simulation.receipts import valid_single_readback
from alpha_research.workflows.iteration import (
    IterationError,
    IterationLedger,
    IterationRunner,
)
from alpha_research.state.launch_lifecycle import project_outcome


class P7AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def test_super_and_optimization_stop_before_first_round(self):
        flag = self.root / "stop"
        flag.touch()
        for workflow in ("super", "optimization"):
            with self.subTest(workflow=workflow):
                callback = Mock()
                result = IterationRunner(
                    self.root, run_one=callback, stop_flag=flag).run(
                    workflow=workflow, objective="test",
                    scope={"region": "USA"}, source_ref=None,
                    max_iterations=2, research_id=workflow + ":" + ("a" if workflow == "super" else "b") * 32)
                callback.assert_not_called()
                self.assertEqual(result["status"], "USER_STOPPED")
                self.assertEqual(result["iteration_status"], "STOPPED")
                self.assertEqual(result["iterations_completed"], 0)
                self.assertFalse(result["simulation_invoked"])
                self.assertFalse(result["alpha_submission_invoked"])

    def test_super_and_optimization_repeated_failure_is_partial(self):
        for workflow in ("super", "optimization"):
            with self.subTest(workflow=workflow):
                callback = Mock(return_value={
                    "status": "candidate_evaluated",
                    "candidate_status": "BELOW_THRESHOLD",
                    "failures": ["LOW_SHARPE"],
                })
                result = IterationRunner(self.root, run_one=callback).run(
                    workflow=workflow, objective="test",
                    scope={"region": "USA"}, source_ref=None,
                    max_iterations=4, research_id=workflow + ":" + ("a" if workflow == "super" else "b") * 32)
                self.assertEqual(callback.call_count, 2)
                self.assertEqual(result["iteration_status"], "PARTIAL")
                self.assertEqual(result["iteration_stop_reason"],
                                 "no_progress_repeated_failure_signature")

    def test_recovery_reentry_keeps_single_immutable_reconciliation(self):
        ledger = IterationLedger(
            self.root, session_id="a"*32, workflow="super", objective="test",
            scope={"region":"USA"}, max_iterations=1)
        ledger.record_round(round_key="iteration:1", status="RECOVERY_REQUIRED")
        ledger.mark_recovery_pending("unknown outcome")
        result = {"status":"candidate_evaluated", "candidate_alpha_id":"A1",
                  "candidate_status":"BELOW_THRESHOLD"}
        ledger.reconcile_recovery(recovery_ref="receipt", result=result)
        ledger.reconcile_recovery(recovery_ref="receipt", result=result)
        self.assertEqual(ledger.record["budget"]["used"], 1)
        self.assertEqual(len(ledger.record["reconciliations"]), 1)
        with self.assertRaises(IterationError):
            ledger.reconcile_recovery(
                recovery_ref="receipt", result={**result, "candidate_alpha_id":"A2"})

    def test_single_readback_requires_valid_candidate_identity(self):
        row = {"alpha_id":"A2", "details":{"id":"A2"}}
        self.assertTrue(valid_single_readback([row], source_alpha_id="A1"))
        for bad in ([], [row, row], [{"alpha_id":12, "details":{}}],
                    [{"alpha_id":"A2"}],
                    [{"alpha_id":"A2", "details":{"id":"A3"}}]):
            with self.subTest(bad=bad):
                self.assertFalse(valid_single_readback(bad))
        self.assertFalse(valid_single_readback([row], source_alpha_id="A2"))

    def test_workbench_projects_iteration_status_independently(self):
        import json
        result = project_outcome(0, json.dumps({
            "status":"candidate_evaluated", "iteration_status":"PARTIAL",
            "iterations_completed":2, "candidate_status":"BELOW_THRESHOLD",
        }), "optimization", self.root)
        self.assertEqual(result["status"], "exited")
        self.assertEqual(result["iteration_status"], "PARTIAL")
        self.assertEqual(result["candidate_status"], "BELOW_THRESHOLD")


if __name__ == "__main__":
    unittest.main()
