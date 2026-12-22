"""Regression contracts for simulation intent."""

from unittest.mock import patch

from alpha_research.domain.task_execution import TaskStorageError
from tests.simulation_case import SimulationCase


class TestSimulationIntent(SimulationCase):
    def test_intent_is_persisted_before_post(self):
        row = self.charge()

        def observe(method, path, **options):
            saved = self.current()
            self.assertEqual(saved["intent_id"], row["intent_id"])
            self.assertIsNotNone(saved["marker_id"])
            return self.network(method, path, **options)

        self.client.request = observe
        self.groups.submit(self.grant, row)
        self.assertEqual(self.attempts(), 1)

    def test_state_machine_requires_ordered_transitions(self):
        self.scenario()
        row = self.publish()
        self.refuse(row)
        with self.assertRaises(TaskStorageError):
            self.groups.charge(self.grant, self.batch, row)
        self.assertEqual(self.attempts(), 0)

    def test_uncertain_outcome_is_terminal_and_cannot_be_reposted(self):
        self.loss()
        self.assertEqual(self.queue()["unresolved"], 1)
        self.assertEqual(self.attempts(), 1)

    def test_reopened_readback_stays_pending_qualification_without_reposting(self):
        self.submit()
        self.complete()
        with patch.object(self.client, "request", wraps=self.network) as client:
            self.assertEqual(self.again()["status"], "READ_BACK")
            self.assertTrue(client.call_args_list)
            self.assertTrue(all(call.args[0] == "GET" for call in client.call_args_list))
        self.assertEqual(self.alphas["/alphas/AA"]["tags"], [])
        self.reopen()
        self.assertEqual(self.again()["status"], "READ_BACK")
        self.assertEqual(self.queue()["qualification_pending"], 1)
        self.assertEqual(len(self.posts), 1)

    def test_intent_creation_refuses_overwrite(self):
        self.scenario()
        first = self.stage()
        with self.assertRaises(TaskStorageError):
            self.publish("z")
        self.assertEqual(self.current()["request_sha"], first["request_sha"])
