"""Offline regression tests for deferred Regular execution evidence."""
from alpha_research.workflows.regular.contracts import normalize_runner_result, platform_settings
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from alpha_research.state.store import read_json, atomic_write_json
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.field_pipeline import StreamingFieldPipeline


class TestStreamingFieldRecovery(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.batch = Path(self.temp.name) / "20261129_120000_abcdef12"
        self.agent = Mock()
        self.agent.stop_flag = None
        self.agent.simulation_slots = 2
        self.settings = {"region": "USA", "delay": 1, "universe": "TOP3000"}
        platform_settings.return_value = self.settings
        self.context = {"dataset_id": "analyst10", "scope": self.settings,
                        "research_id": "test", "objective": "test",
                        "research_type": "REGULAR", "platform_case_key": "case",
                        "platform_run_id": "run", "started_at": "test",
                        "dataset_selection": {}, "fields": [{"id": "field_a"}]}
        self.pipeline = StreamingFieldPipeline(self.agent, self.batch, self.context)
        self.variant = {"field_id": "field_a", "expression": "rank(field_a)",
                        "research": {"idea": "test", "failure_criterion": "test"}}
        self.validation = {"rank(field_a)": {"fields": ["field_a"], "operator_count": 1}}

    def publish_plan(self):
        self.agent.gateway.call.return_value = {"limit": 8, "available": 8}
        self.agent.simulation.execute.return_value = {"status": "SUBMITTED", "job_id": "job"}
        self.pipeline.collect = Mock()
        self.pipeline.publish(target_fields=["field_a"], variants=[self.variant],
                              validation=self.validation, failures=[], final=True)
        return read_json(self.pipeline.plan_path)

    def test_lost_submit_receipt_blocks_further_dispatch(self):
        self.agent.gateway.call.return_value = {"limit": 8, "available": 8}
        self.agent.simulation.execute.side_effect = TimeoutError("lost response")
        with self.assertRaises(BatchRecoveryRequired):
            self.pipeline.publish(target_fields=["field_a"], variants=[self.variant],
                                  validation=self.validation, failures=[], final=True)
        child = self.pipeline._child(1)
        self.assertEqual(read_json(child / "execution_failure.json")["status"],
                         "RECOVERY_REQUIRED")
        with self.assertRaises(BatchRecoveryRequired):
            self.pipeline._wait_slot()
        self.agent.simulation.execute.assert_called_once()

    def test_failed_collection_is_not_collected_twice(self):
        child = self.pipeline._child(1)
        self.pipeline.jobs["job"] = child
        self.agent.gateway.call.return_value = {"status": "COMPLETE", "job_id": "job",
                                                "result": None}
        normalize_runner_result.side_effect = ValueError("invalid result")
        self.pipeline.collect(wait_seconds=0)
        self.assertEqual(self.pipeline.jobs, {})
        self.assertEqual(read_json(child / "execution_failure.json")["status"],
                         "RECOVERY_REQUIRED")
        with self.assertRaises(BatchRecoveryRequired):
            self.pipeline.drain()

    def test_recovery_rejects_changed_parent_validation(self):
        plan = self.publish_plan()
        plan["validation"]["rank(field_a)"]["operator_count"] = 99
        with self.assertRaisesRegex(BatchRecoveryRequired, "validation differs"):
            self.pipeline.recover_and_qualify(plan, resume_published=True)
        self.agent.simulation.execute.assert_called_once()

    def test_missing_intent_with_execution_evidence_blocks_resume(self):
        plan = self.publish_plan()
        child = self.pipeline._child(1)
        atomic_write_json(child / "simulation_raw.json", {"alpha_results": []})
        with self.assertRaisesRegex(BatchRecoveryRequired, "execution evidence"):
            self.pipeline.recover_and_qualify(plan, resume_published=True)
        self.agent.simulation.execute.assert_called_once()


if __name__ == "__main__":
    unittest.main()
