"""Regression contracts for simulation scope."""

from dataclasses import replace
from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from tests.simulation_case import SimulationCase


class SimulationScopeTests(SimulationCase):
    def test_submission_rejects_changes_to_each_execution_identity(self):
        self.charge()
        for field, value in (
            ("task_id", uuid4().hex),
            ("research_id", "outside"),
            ("execution_id", uuid4().hex),
            ("launch_id", uuid4().hex),
            ("lease", uuid4()),
        ):
            with self.subTest(field=field):
                with self.assertRaises(TaskStorageError):
                    self.groups.submit(replace(self.grant, **{field: value}), self.packet)
                self.assertFalse(self.posts)
                self.assertEqual(self.attempts(), 0)


class AtomicSimulationIntentTests(SimulationCase):
    def test_competing_post_reservations_have_one_winner(self):
        row = self.charge()
        self.assertCountEqual(
            self.race(lambda i: self.groups.submit(self.grant, row)["attempt_status"]),
            ["SUBMITTED", "TASK_REJECTED"],
        )
        self.assertEqual((self.attempts(), len(self.posts)), (1, 1))

    def test_interrupted_receipt_keeps_occupancy_until_original_location_arrives(self):
        row = self.crash("receipt")
        self.refuse(row)
        self.refuse(row, intent_id=None)
        self.assertEqual(self.current()["attempt_status"], "SUBMITTING")
        queue = self.queue()
        self.assertEqual((queue["submitted"], queue["unresolved"]), (0, 1))
        self.assertEqual(self.occupied(), 2)
        self.assertEqual(self.results(), 0)
        self.reopen()
        self.refuse(row)
        ack = self.late(row)
        self.assertEqual(ack["attempt_status"], "SUBMITTED")
        self.assertEqual(ack["location"], "/simulations/one")
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.attempts(), 1)

    def test_unknown_outcome_rejects_external_response_path(self):
        row = self.crash("receipt")
        self.assertEqual(self.late(row, "file:///other")["attempt_status"], "UNKNOWN")
        self.assertIsNone(self.current()["location"])

    def test_unknown_outcome_cannot_return_to_posting(self):
        row = self.loss()
        with self.assertRaises(TaskStorageError):
            self.retry(row)
        self.assertEqual(self.attempts(), 1)
