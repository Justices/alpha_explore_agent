"""Offline regression tests for deferred Regular execution evidence."""

from tests.portable_temp import TemporaryDirectory
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from alpha_research.workflows.regular.batch_context import BatchContext
from alpha_research.state.store import read_json, atomic_write_json
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.errors import network_recovery_code
from alpha_research.workflows.regular.field_pipeline import FieldPipelineFactory
from alpha_research.integrations.brain.gateway import GatewayError
from alpha_research.simulation.receipts import SimulationReadbackError


class TestStreamingFieldRecovery(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.batch = Path(self.temp.name).resolve() / "20261129_120000_abcdef12"
        self.agent = Mock()
        self.agent.gateway.supports_deferred_simulations = True
        self.agent.stop_flag = None
        self.agent.simulation_slots = 2
        self.settings = {"region": "USA", "delay": 1, "universe": "TOP3000"}
        self.addCleanup(patch.stopall)
        patch(
            "alpha_research.workflows.regular.field_pipeline.producer.platform_settings",
            return_value=self.settings,
        ).start()
        patch(
            "alpha_research.workflows.regular.field_pipeline.groups.platform_settings",
            return_value=self.settings,
        ).start()
        patch(
            "alpha_research.workflows.regular.field_pipeline.recovery.platform_settings",
            return_value=self.settings,
        ).start()
        self.context = {
            "dataset_id": "analyst10",
            "scope": self.settings,
            "research_id": "test",
            "objective": "test",
            "research_type": "REGULAR",
            "platform_case_key": "case",
            "platform_run_id": "run",
            "started_at": "test",
            "dataset_selection": {},
            "fields": [{"id": "field_a"}],
            "operators": [],
            "operator_catalog": [],
        }
        self.context = BatchContext.from_record(self.batch, self.context)
        self.pipeline = FieldPipelineFactory(
            gateway=self.agent.gateway,
            simulation=self.agent.simulation,
            simulation_cache=self.agent.simulation_cache,
            batches=self.agent.batches,
            recovery=self.agent.recovery,
            case_evidence=self.agent.case_evidence,
            stop_flag=self.agent.stop_flag,
            slots=self.agent.simulation_slots,
        ).create(self.batch, self.context)
        self.variant = {
            "field_id": "field_a",
            "expression": "rank(field_a)",
            "research": {"idea": "test", "failure_criterion": "test"},
        }
        self.validation = {
            "rank(field_a)": {"fields": ["field_a"], "operator_count": 1}
        }

    def publish_plan(self):
        self.agent.gateway.call.return_value = {"limit": 8, "available": 8}
        self.agent.simulation.execute.return_value = {
            "status": "SUBMITTED",
            "job_id": "job",
        }
        self.pipeline.dispatcher.collect = Mock(
            side_effect=lambda **_: self.pipeline.dispatcher.jobs.clear()
        )
        self.pipeline.producer.publish(
            target_fields=["field_a"],
            variants=[self.variant],
            validation=self.validation,
            failures=[],
            final=True,
        )
        self.pipeline.dispatcher.drain()
        return read_json(self.pipeline.producer.repository.plan_path)

    def test_lost_submit_receipt_blocks_further_dispatch(self):
        self.agent.gateway.call.return_value = {"limit": 8, "available": 8}
        self.agent.simulation.execute.side_effect = TimeoutError("lost response")
        with self.assertRaises(BatchRecoveryRequired):
            self.pipeline.producer.publish(
                target_fields=["field_a"],
                variants=[self.variant],
                validation=self.validation,
                failures=[],
                final=True,
            )
            self.pipeline.dispatcher.drain()
        child = self.pipeline.producer.repository.child(1)
        self.assertEqual(
            read_json(child / "execution_failure.json")["status"], "RECOVERY_REQUIRED"
        )
        with self.assertRaises(BatchRecoveryRequired):
            self.pipeline.dispatcher.wait_slot()
        self.agent.simulation.execute.assert_called_once()

    def test_failed_collection_is_not_collected_twice(self):
        child = self.pipeline.producer.repository.child(1)
        self.pipeline.dispatcher.jobs["job"] = child
        self.agent.gateway.call.return_value = {
            "status": "COMPLETE",
            "job_id": "job",
            "result": None,
        }
        self.pipeline.dispatcher.collect(wait_seconds=0)
        self.assertEqual(self.pipeline.dispatcher.jobs, {})
        self.assertEqual(
            read_json(child / "execution_failure.json")["status"], "RECOVERY_REQUIRED"
        )
        with self.assertRaises(BatchRecoveryRequired):
            self.pipeline.dispatcher.drain()

    def test_readback_failure_code_reaches_campaign_through_dispatcher(self):
        child = self.pipeline.producer.repository.child(1)
        self.pipeline.dispatcher.jobs["job"] = child
        self.agent.gateway.call.return_value = {
            "status": "UNRESOLVED", "job_id": "job", "error_code": "SIMULATION_READBACK_PENDING",
        }
        self.pipeline.dispatcher.collect(wait_seconds=0)
        self.agent.gateway.call.return_value = {"limit": 8, "available": 0}
        with self.assertRaises(BatchRecoveryRequired) as caught:
            self.pipeline.dispatcher.wait_slot()
        self.assertEqual(network_recovery_code(caught.exception), "SIMULATION_READBACK_PENDING")

    def test_platform_execution_failure_is_saved_and_blocks_further_dispatch(self):
        child = self.pipeline.producer.repository.child(1)
        self.pipeline.dispatcher.jobs["job"] = child
        self.agent.gateway.call.return_value = {
            "status": "UNRESOLVED", "job_id": "job", "error_code": "SIMULATION_RESOURCE_LIMIT",
        }
        self.pipeline.dispatcher.collect(wait_seconds=0)
        failure = read_json(child / "execution_failure.json")
        self.assertEqual(failure["recovery_code"], "SIMULATION_RESOURCE_LIMIT")
        self.assertIn("资源", failure["reason"])
        with self.assertRaises(BatchRecoveryRequired) as caught:
            self.pipeline.dispatcher.wait_slot()
        self.assertIsNone(network_recovery_code(caught.exception))
        self.agent.simulation.execute.assert_not_called()

    def test_integrity_failure_dominates_mixed_collection_errors(self):
        dispatcher = self.pipeline.dispatcher
        for number in (1, 2):
            dispatcher.jobs[f"job{number}"] = self.pipeline.producer.repository.child(number)
        self.agent.gateway.call.side_effect = [
            {"status": "UNRESOLVED", "job_id": "job1", "error_code": "SIMULATION_READBACK_PENDING"},
            {"status": "COMPLETE", "job_id": "job2", "result": {}},
        ]
        self.agent.simulation.collect.side_effect = SimulationReadbackError("identity mismatch")
        with self.assertRaises(BatchRecoveryRequired) as caught:
            dispatcher.drain()
        self.assertEqual(len(dispatcher.failed), 2)
        self.assertIsNone(network_recovery_code(caught.exception))

    def test_submit_network_error_does_not_hide_integrity_error_during_drain(self):
        dispatcher = self.pipeline.dispatcher
        dispatcher.jobs["job"] = self.pipeline.producer.repository.child(1)
        self.agent.gateway.call.return_value = {"status": "COMPLETE", "job_id": "job", "result": {}}
        self.agent.simulation.collect.side_effect = SimulationReadbackError("identity mismatch")
        dispatcher._queue.put({"group": 2})
        with patch.object(dispatcher, "enqueue", side_effect=GatewayError(
                "fixture", code="SIMULATION_OUTCOME_UNKNOWN")):
            dispatcher._consume()
        with self.assertRaises(BatchRecoveryRequired) as caught:
            dispatcher._check_consumer()
        self.assertIsNone(network_recovery_code(caught.exception))

    def test_connection_outage_dominates_deferable_readback_failure(self):
        dispatcher = self.pipeline.dispatcher
        dispatcher.jobs["job"] = self.pipeline.producer.repository.child(1)
        self.agent.gateway.call.return_value = {
            "status": "UNRESOLVED", "job_id": "job", "error_code": "SIMULATION_READBACK_PENDING",
        }
        dispatcher._queue.put({"group": 2})
        with patch.object(dispatcher, "enqueue", side_effect=GatewayError(
                "fixture", code="CONNECTION_UNAVAILABLE")):
            dispatcher._consume()
        with self.assertRaises(BatchRecoveryRequired) as caught:
            dispatcher._check_consumer()
        self.assertEqual(network_recovery_code(caught.exception), "CONNECTION_UNAVAILABLE")

    def test_recovery_rejects_changed_parent_validation(self):
        plan = self.publish_plan()
        plan["validation"]["rank(field_a)"]["operator_count"] = 99
        with self.assertRaisesRegex(BatchRecoveryRequired, "validation differs"):
            self.pipeline.recovery.recover_and_qualify(plan, resume_published=True)
        self.agent.simulation.execute.assert_called_once()

    def test_missing_intent_with_execution_evidence_blocks_resume(self):
        plan = self.publish_plan()
        child = self.pipeline.producer.repository.child(1)
        atomic_write_json(child / "simulation_raw.json", {"alpha_results": []})
        with self.assertRaisesRegex(BatchRecoveryRequired, "execution evidence"):
            self.pipeline.recovery.recover_and_qualify(plan, resume_published=True)
        self.agent.simulation.execute.assert_called_once()


if __name__ == "__main__":
    unittest.main()
