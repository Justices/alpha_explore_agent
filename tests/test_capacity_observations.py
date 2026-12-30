"""Regression contracts for capacity observations."""

from tests.simulation_case import SimulationCase


class CapacityObservationTests(SimulationCase):
    def test_diagnostics_partition_only_owned_pending_without_releasing_slots(self):
        self.loss()
        self.assertEqual(self.queue()["unresolved"], 1)
        self.assertEqual(self.attempts(), 1)
        self.assertEqual(self.task_progress(self.register())["expression_queue"]["unresolved"],0)
        self.assertEqual(self.occupied(),2)
