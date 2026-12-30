"""The production and diagnostic pipelines share one durable group owner."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from alpha_research.application.simulation_execution import SimulationResults, SimulationSubmission
from alpha_research.integrations.brain.runtime.database_groups import DatabaseGroups
from alpha_research.state.postgresql.simulations import SimulationStore
from alpha_research.state.postgresql.tasks import TaskQueries


class FieldPipelineArchitectureTests(unittest.TestCase):
    def test_pipeline_composes_producer_queue_and_consumer(self):
        for diagnostic in (False, True):
            with self.subTest(diagnostic=diagnostic):
                groups = Mock(spec=DatabaseGroups)
                groups.publish.return_value = {"new_publication": True}
                groups.charge.return_value = {"charged_at": "fixture", "attempt_id": None}
                worker = SimulationSubmission(groups, check_stop=lambda: False, collect=self.fail)
                worker.submit_new(Mock(), {}, group_key="one", settings={}, variants=[{}], diagnostic=diagnostic)
                self.assertEqual([c[0] for c in groups.method_calls], ["publish", "prepare", "charge", "submit"])
                self.assertIs(groups.publish.call_args.kwargs["diagnostic"], diagnostic)

    def test_pipeline_responsibilities_are_separate(self):
        groups = Mock(spec=DatabaseGroups)
        groups.publish.return_value = {"new_publication": False}
        worker = SimulationSubmission(groups, check_stop=lambda: False, collect=self.fail)
        worker.submit_new(SimpleNamespace(research_id="r"), {}, group_key="one", settings={}, variants=[])
        groups.read.assert_called_once_with("r", "one")
        groups.submit.assert_not_called()
        groups.charge.assert_not_called()
        self.assertFalse(hasattr(SimulationStore, "submit"))

    def test_reconciliation_cannot_schedule_or_invoke_a_model(self):
        self.assertFalse(hasattr(TaskQueries, "resume"))
        groups = Mock(spec=DatabaseGroups)
        groups.reconcile.return_value = {"status": "UNKNOWN"}
        worker = SimulationResults(read=groups.read, context=groups.context, reconcile=groups.reconcile,
                                   verify_tags=None, check_stop=self.fail, wait_seconds=1)
        result = worker.complete_group(SimpleNamespace(research_id="research-id"), "group-key")
        self.assertEqual(result, groups.reconcile.return_value)
        groups.reconcile.assert_called_once_with("research-id", "group-key")
        self.assertEqual(len(groups.method_calls), 1)
        self.assertFalse(hasattr(worker, "submit_new"))
        self.assertFalse(hasattr(worker, "evaluate"))


class PlatformFailureBoundaryTests(unittest.TestCase):
    def test_port_failure_contract_preserves_adapter_error_identity(self):
        from alpha_research.domain import platform_failures as contract
        from alpha_research.integrations.brain import common, catalog_error_codes
        self.assertIs(common.PlatformError, contract.PlatformError)
        self.assertIs(common.NETWORK_FAILURE_MESSAGES, contract.NETWORK_FAILURE_MESSAGES)
        self.assertIs(common.SIMULATION_FAILURE_MESSAGES, contract.SIMULATION_FAILURE_MESSAGES)
        self.assertIs(catalog_error_codes.CATALOG_FAILURE_CODES, contract.CATALOG_FAILURE_CODES)
        failure = common.PlatformNetworkError("SIMULATION_OUTCOME_UNKNOWN")
        self.assertIsInstance(failure, contract.PlatformError)
        self.assertEqual(failure.recovery_code, "SIMULATION_OUTCOME_UNKNOWN")
