"""The production and diagnostic pipelines share one durable group owner."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from alpha_research.application.database_execution import DatabaseExecution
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
                worker = DatabaseExecution(Mock(), groups)
                worker.submit_new(Mock(), {}, group_key="one", settings={}, variants=[{}], diagnostic=diagnostic)
                self.assertEqual([c[0] for c in groups.method_calls], ["publish", "prepare", "charge", "submit"])
                self.assertIs(groups.publish.call_args.kwargs["diagnostic"], diagnostic)

    def test_pipeline_responsibilities_are_separate(self):
        groups = Mock(spec=DatabaseGroups)
        groups.publish.return_value = {"new_publication": False}
        worker = DatabaseExecution(Mock(), groups)
        worker.submit_new(SimpleNamespace(research_id="r"), {}, group_key="one", settings={}, variants=[])
        groups.read.assert_called_once_with("r", "one")
        groups.submit.assert_not_called()
        groups.charge.assert_not_called()
        self.assertFalse(hasattr(SimulationStore, "submit"))

    def test_reconciliation_cannot_schedule_or_invoke_a_model(self):
        self.assertFalse(hasattr(TaskQueries, "resume"))
        calls, groups = Mock(), Mock(spec=DatabaseGroups)
        groups.reconcile.return_value = {"status": "UNKNOWN"}
        worker = DatabaseExecution(calls, groups)
        result = worker.reconcile("research-id", "group-key")
        self.assertEqual(result, groups.reconcile.return_value)
        groups.reconcile.assert_called_once_with("research-id", "group-key")
        self.assertEqual(len(groups.method_calls), 1)
        self.assertEqual(calls.mock_calls, [])


class PlatformFailureBoundaryTests(unittest.TestCase):
    def test_port_failure_contract_preserves_adapter_error_identity(self):
        from alpha_research.domain import platform_failures as contract
        from alpha_research.integrations.brain import common, catalog_error_codes
        self.assertIs(common.PlatformError, contract.PlatformError)
        self.assertIs(common.ManualCatalogRequired, contract.ManualCatalogRequired)
        self.assertIs(common.NETWORK_FAILURE_MESSAGES, contract.NETWORK_FAILURE_MESSAGES)
        self.assertIs(common.SIMULATION_FAILURE_MESSAGES, contract.SIMULATION_FAILURE_MESSAGES)
        self.assertIs(catalog_error_codes.CATALOG_FAILURE_CODES, contract.CATALOG_FAILURE_CODES)
        failure = common.PlatformNetworkError("SIMULATION_OUTCOME_UNKNOWN")
        self.assertIsInstance(failure, contract.PlatformError)
        self.assertEqual(failure.recovery_code, "SIMULATION_OUTCOME_UNKNOWN")
