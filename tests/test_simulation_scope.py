"""Regression contracts for simulation scope."""


from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from tests.simulation_case import SimulationCase


class SimulationScopeTests(SimulationCase):
    def test_valid_signature_does_not_authorize_execution(self):
        self.scenario()
        published=self.publish()
        self.assertEqual(published["status"],"PUBLISHED")
        self.refuse(published)

    def test_mismatched_scope_cannot_be_signed_around(self):
        self.wrong_lease(research_id="another-study")

    def test_simulation_request_drift_is_rejected(self):
        self.refuse(self.charge(),request_sha="1"*64)

    def test_bad_signature_is_rejected(self):
        self.refuse(self.charge(),group_sha="0"*64)

    def test_expired_receipt_is_rejected(self):
        self.wrong_lease(launch_id=uuid4().hex)

    def test_must_be_single_simulation_attempt(self):
        self.refuse(self.submit())
        self.assertEqual(self.attempts(),1)


class AtomicSimulationIntentTests(SimulationCase):
    def test_duplicate_intents_compete_under_single_writer_lock(self):
        self.scenario()
        self.assertCountEqual(self.race(lambda i:self.publish()["new_publication"]),[True,False])

    def test_competing_post_reservations_have_one_winner(self):
        row=self.charge()
        self.assertCountEqual(self.race(lambda i:self.groups.submit(self.grant,row)["attempt_status"]),["SUBMITTED","TASK_REJECTED"])
        self.assertEqual(len(self.posts),1)

    def test_unknown_outcome_requires_verified_local_response(self):
        row=self.crash("receipt")
        self.assertEqual(self.late(row)["location"],"/simulations/one")
        self.assertEqual(len(self.posts),1)

    def test_unknown_outcome_rejects_external_response_path(self):
        row=self.crash("receipt")
        self.assertEqual(self.late(row,"file:///other")["attempt_status"],"UNKNOWN")
        self.assertIsNone(self.current()["location"])

    def test_unknown_outcome_cannot_return_to_posting(self):
        row=self.loss()
        with self.assertRaises(TaskStorageError):
            self.retry(row)
        self.assertEqual(self.attempts(),1)
