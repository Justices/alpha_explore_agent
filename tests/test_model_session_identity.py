"""Regression contracts for model session index."""

from dataclasses import replace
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

    def test_independent_recorders_merge_same_session_without_lost_update(self):
        self.route()
        first = self.replay()
        second = self.reserve("next", model=self.reopen())
        self.assertEqual(second["session_id"], first["session_id"])
        self.assertNotEqual(second["call_id"], first["call_id"])

    def test_reopen_replays_settled_call_without_provider(self):
        self.route()
        ticket = self.reserve()
        self.model.settle(ticket, response=self.response)
        provider = Mock()
        self.assertEqual(self.invoke(provider, model=self.reopen())[1], ticket["call_id"])
        provider.assert_not_called()

    def test_wrong_session_id_blocks_replay(self):
        self.route()
        self.conflict(identity=replace(self.request.identity, session_id="0" * 32))

    def test_invalid_session_id_is_rejected(self):
        with self.assertRaises(ValueError):
            DecisionIdentity.create("../foreign", research_id="one")

    def test_session_id_cannot_be_reused_by_a_different_research(self):
        self.route()
        self.conflict(identity=replace(self.request.identity, research_id="other"))

    def test_call_id_cannot_be_transplanted_between_positions(self):
        self.route()
        first = self.replay()
        second = self.reserve("next")
        with self.assertRaises(TaskStorageError):
            self.model.settle(dict(second, call_id=first["call_id"]), response=self.response)
