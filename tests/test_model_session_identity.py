"""Regression contracts for model session index."""

from unittest.mock import Mock

from alpha_research.agents.decisions import DecisionIdentity
from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase


class SessionIndexTests(ModelCase):
    def test_batch_binding_before_explicit_session_start_keeps_index(self):
        self.route()
        self.assertEqual(self.reserve()["session_id"], self.request.identity.session_id)

    def test_unrelated_batch_cannot_replace_settled_call(self):
        self.route()
        ticket = self.replay()
        with self.assertRaises(TaskStorageError):
            self.reserve(batch=dict(self.batch, batch_id="unrelated"))
        self.assertEqual(self.model.read(ticket)["ticket"], ticket)

    def test_later_response_does_not_change_earlier_result(self):
        self.route()
        first = self.replay()
        self.model.settle(self.reserve("later"), response=ProviderResponse.create({"later": 1}))
        self.assertEqual(self.reserve(), first)
        self.assertNotIn("later", self.model.read(first)["response"]["result"])

    def test_partial_ticket_is_rejected(self):
        self.route()
        ticket = self.replay()
        with self.assertRaises(TaskStorageError):
            self.model.read({k: ticket[k] for k in ("session_id", "batch_id", "call_id")})

    def test_reopen_replays_settled_call_without_provider(self):
        self.route()
        ticket = self.reserve()
        self.model.settle(ticket, response=self.response)
        provider = Mock()
        self.assertEqual(self.invoke(provider, model=self.reopen())[1], ticket["call_id"])
        provider.assert_not_called()

    def test_invalid_session_id_is_rejected(self):
        with self.assertRaises(ValueError):
            DecisionIdentity.create("../foreign", research_id="one")

    def test_successive_positions_share_a_session_but_not_a_call_id(self):
        self.route()
        first = self.replay()
        saved = self.model.read(first)
        second = self.reserve("field/2", model=self.reopen())
        self.assertEqual(second["reservation_no"], 2)
        self.assertEqual(second["session_id"], first["session_id"])
        self.assertNotEqual(second["call_id"], first["call_id"])
        with self.assertRaises(TaskStorageError):
            self.model.read(dict(first, call_id=second["call_id"]))
        with self.assertRaises(TaskStorageError):
            self.model.settle(dict(second, call_id=first["call_id"]), response=self.response)
        self.assertEqual(self.reopen().read(first), saved)
