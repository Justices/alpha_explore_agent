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

    def test_one_session_keeps_distinct_batch_memberships(self):
        self.route()
        ticket = self.replay()
        with self.assertRaises(TaskStorageError):
            self.reserve(batch=dict(self.batch,batch_id="unrelated"))
        self.assertEqual(self.model.read(ticket)["ticket"],ticket)

    def test_rebinding_old_batch_does_not_copy_later_call_or_rewrite_index(self):
        self.route()
        first = self.replay()
        self.model.settle(self.reserve("later"),response=ProviderResponse.create({"later":1}))
        self.assertEqual(self.reserve(),first)
        self.assertNotIn("later",self.model.read(first)["response"]["result"])

    def test_unbound_session_history_still_attaches_to_first_batch(self):
        self.route()
        self.forged("batch_id",drop=True)

    def test_unbound_call_is_attached_only_to_its_first_batch(self):
        self.route()
        self.forged("batch_id","rebind")

    def test_v2_rejects_missing_and_extra_contract_fields(self):
        self.route()
        self.forged("session_id",drop=True)
        self.forged("unrecognized","field")

    def test_previous_three_field_index_is_rejected_not_migrated(self):
        self.route()
        ticket = self.replay()
        with self.assertRaises(TaskStorageError):
            self.model.read({k:ticket[k] for k in ("session_id","batch_id","call_id")})

    def test_independent_recorders_merge_same_session_without_lost_update(self):
        self.route()
        first = self.replay()
        second = self.reserve("next",model=self.reopen())
        self.assertEqual(second["session_id"],first["session_id"])
        self.assertNotEqual(second["call_id"],first["call_id"])

    def test_index_write_crash_can_repair_from_manifest_without_provider(self):
        self.route()
        ticket = self.reserve()
        self.model.settle(ticket,response=self.response)
        provider = Mock()
        self.assertEqual(self.invoke(provider,model=self.reopen())[1],ticket["call_id"])
        provider.assert_not_called()

    def test_corrupt_session_index_blocks_before_model_call(self):
        self.route()
        self.conflict(identity=replace(self.request.identity, session_id="0"*32))

    def test_explicit_session_id_cannot_escape_session_directory(self):
        with self.assertRaises(ValueError):
            DecisionIdentity.create("../foreign",research_id="one")

    def test_session_id_cannot_be_reused_by_a_different_research(self):
        self.route()
        self.conflict(identity=replace(self.request.identity,research_id="other"))

    def test_missing_current_contract_fields_fail_closed(self):
        self.route()
        self.forged("invocation_sha",drop=True)

    def test_unrecognized_index_version_rejected(self):
        self.route()
        self.forged("version",99)

    def test_current_index_rejects_unsafe_call_id(self):
        self.route()
        self.forged("call_id","../id")

    def test_cross_batch_duplicate_call_is_rejected(self):
        self.route()
        first = self.replay()
        second = self.reserve("next")
        with self.assertRaises(TaskStorageError):
            self.model.settle(dict(second,call_id=first["call_id"]),response=self.response)

    def test_persisted_duplicate_call_owner_is_rejected_even_if_union_matches(self):
        self.route()
        self.forged("research_id",drop=True)

    def test_pure_index_merge_rejects_conflicting_aggregate(self):
        self.route()
        self.forged("reservation_no",99999)
