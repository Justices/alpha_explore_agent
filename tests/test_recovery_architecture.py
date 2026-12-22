"""Recovery preserves the original dispatch and separates reads from authority."""
import unittest
from unittest.mock import Mock

from alpha_research.application.database_execution import DatabaseExecution
from alpha_research.application.database_supervisor import DatabaseSupervisor
from alpha_research.state.postgresql.simulations import SimulationStore
from alpha_research.state.postgresql.tasks import TaskQueries, TaskSupervisorStore


class RecoveryArchitectureTests(unittest.TestCase):
    def test_recovery_is_a_composition_package(self):
        for owner, methods in (
            (DatabaseSupervisor, ("current", "resume", "stop")),
            (DatabaseExecution, ("decision", "reconcile")),
            (SimulationStore, ("read", "admit", "mark", "unsent", "receipt", "settle")),
        ):
            for method in methods:
                self.assertTrue(callable(getattr(owner, method)), method)
        self.assertTrue(callable(TaskQueries.inspect))
        self.assertFalse(hasattr(TaskQueries, "resume"))
        self.assertTrue(callable(TaskSupervisorStore.load))

    def test_recovery_capabilities_are_separated(self):
        schedule, calls, groups = Mock(), Mock(), Mock()
        groups.reconcile.return_value = {"status": "UNKNOWN"}
        worker = DatabaseExecution(schedule, calls, groups)
        result = worker.reconcile("research-id", "group-key")
        self.assertEqual(result, groups.reconcile.return_value)
        groups.reconcile.assert_called_once_with("research-id", "group-key")
        self.assertEqual(len(groups.method_calls), 1)
        self.assertEqual(schedule.mock_calls, [])
        self.assertEqual(calls.mock_calls, [])
