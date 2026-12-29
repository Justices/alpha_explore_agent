"""Regression contracts for model transaction boundary."""

from unittest.mock import Mock, patch
from threading import RLock

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.database_model import ModelDelivery
from alpha_research.application.launch_handoff import DeliveryGate
from alpha_research.application.task_composition import database_application
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.state.postgresql.model_calls import ModelDecisionStore

from tests.model_case import ModelCase


class ModelTransactionBoundaryTests(ModelCase):
    def test_substitute_journal_cannot_deliver_without_a_new_permit(self):
        self.route()
        reserve = ModelDecisionStore.reserve
        provider, prepare = Mock(), Mock()

        def stripped(store, *args):
            ticket = reserve(store, *args)
            ticket.pop("delivery_permit")
            return ticket

        with patch.object(ModelDecisionStore, "reserve", stripped):
            with self.assertRaisesRegex(TaskStorageError, "MODEL_DELIVERY_PERMIT_REQUIRED"):
                self.invoke(ModelDelivery(lambda: False, provider, prepare=prepare))
        provider.assert_not_called()
        prepare.assert_not_called()
        self.assertEqual(self.totals()["in_flight"], 1)
        ticket = self.model.lookup(self.grant.research_id, self.position)
        self.assertIsNone(self.model.read(ticket)["audit"])

    def test_replacement_factory_interruption_is_an_unknown_contact(self):
        runtime, config = self.production_fixture()
        queued = self.register(configuration=config)
        factory = Mock(side_effect=ConnectionError("contact during construction"))
        with database_application(environment=self.env, runtime=runtime, model_factory=factory) as app:
            app.supervisor.dispatch()
            closed = app.supervisor.wait(queued["task_id"])
        factory.assert_called_once()
        self.assertEqual(closed["status"], "unresolved")
        self.assertEqual(self.reader.model_totals(queued["task_id"])["unknown"], 1)
        self.assertFalse(self.posts)

    def test_model_gate_revoked_after_last_read_has_no_provider_contact(self):
        self.route()
        gate = DeliveryGate(RLock(), lambda: False)
        provider = Mock()

        def last_read():
            gate.revoke()
            return False

        with self.assertRaisesRegex(TaskStorageError, "TASK_STOPPED"):
            self.invoke(ModelDelivery(last_read, provider, handoff=gate.handoff))
        provider.assert_not_called()
        ticket = self.model.lookup(self.grant.research_id, self.position)
        self.assertEqual(self.model.read(ticket)["response"]["error_code"], "NOT_DISPATCHED")

    def test_stopped_before_contact_is_a_settled_local_error(self):
        self.route()
        contact = Mock(side_effect=AssertionError("provider construction"))
        with self.assertRaises(TaskStorageError):
            self.invoke(ModelDelivery(lambda: True, contact))
        ticket = self.model.lookup(self.grant.research_id, self.position)
        record = self.model.read(ticket)
        self.assertNotIn("delivery_permit", ticket)
        self.assertEqual(record["audit"]["contract"], "local_delivery_v1")
        self.assertEqual(record["response"], {"status": "error", "error_code": "NOT_DISPATCHED"})
        self.assertIsNone(self.totals()["reported_input"])
        self.assertEqual(self.totals()["calls"], 1)
        with self.assertRaises(TaskStorageError):
            self.invoke(contact)
        contact.assert_not_called()

    def test_provider_side_stop_exception_remains_unknown(self):
        self.route()
        provider = Mock(side_effect=TaskStorageError("TASK_STOPPED"))
        with self.assertRaises(TaskStorageError):
            self.invoke(ModelDelivery(lambda: False, provider))
        self.assertEqual(self.totals()["unknown"], 1)
        self.assertEqual(provider.call_count, 1)

    def test_lost_settlement_confirmation_reads_the_original_call(self):
        self.route()
        settle = ModelDecisionStore.settle
        provider = Mock(return_value=self.response)

        def lose_ack(*args, **kwargs):
            settle(*args, **kwargs)
            raise TaskStorageError("DATABASE_UNAVAILABLE")

        with patch.object(ModelDecisionStore, "settle", lose_ack):
            decision, _ = self.invoke(provider)
        self.assertEqual(decision, self.response.decision)
        self.assertEqual((self.totals()["calls"], self.totals()["unknown"], provider.call_count), (1, 0, 1))

    def test_overcommitted_account_cannot_reserve_a_model_call(self):
        self.route()
        self.external_occupancy(8)
        provider = Mock()
        with self.assertRaisesRegex(TaskStorageError, "CAPACITY_WAIT"):
            self.invoke(provider)
        provider.assert_not_called()
        self.assertEqual(self.totals()["calls"], 0)

    def test_changed_thread_is_not_a_lost_acknowledgement(self):
        from alpha_research.state.fingerprint import fingerprint_json
        self.route()
        original = ModelDecisionStore.settle
        provider = Mock(return_value=self.response)

        def different(store, ticket, payload, audit):
            changed = dict(payload, thread_id="other-thread")
            original(store, ticket, changed, dict(audit, response_sha=fingerprint_json(changed)))
            raise TaskStorageError("DATABASE_UNAVAILABLE")

        with patch.object(ModelDecisionStore, "settle", different):
            with self.assertRaisesRegex(TaskStorageError, "MODEL_RECONCILIATION_REQUIRED"):
                self.invoke(provider)
        self.assertEqual(provider.call_count, 1)

    def test_lost_ack_rejects_same_decision_with_changed_usage_model_metadata_or_audit(self):
        self.route()
        settle = ModelDecisionStore.settle
        read = ModelDecisionStore.read

        def lose_ack(*args):
            settle(*args)
            raise TaskStorageError("COMMIT_UNKNOWN")

        for index, field in enumerate(("token_in", "reported_model", "receipt", "duration_ms"), 1):
            def changed(store, ticket):
                saved = read(store, ticket)
                if field == "duration_ms":
                    saved["audit"][field] = 123
                elif field == "receipt":
                    saved["response"][field]["request_metadata"] = {"source": "another"}
                else:
                    saved["response"][field] = 33 if field == "token_in" else "other-model"
                return saved

            provider = Mock(return_value=self.response)
            with (self.subTest(field=field), patch.object(ModelDecisionStore, "settle", lose_ack),
                  patch.object(ModelDecisionStore, "read", changed)):
                with self.assertRaisesRegex(TaskStorageError, "MODEL_RECONCILIATION_REQUIRED"):
                    self.invoke(provider, position=f"field/{index}")
                self.assertEqual(provider.call_count, 1)
        self.assertEqual(self.totals()["calls"], 4)

    def test_final_guard_stops_completion_after_a_potentially_networked_preparer(self):
        self.route()
        provider = Mock()
        delivery = ModelDelivery(Mock(side_effect=[False, True]), provider, prepare=lambda request, _: request)
        with self.assertRaisesRegex(TaskStorageError, "TASK_STOPPED"):
            self.invoke(delivery)
        provider.assert_not_called()
        ticket = self.model.lookup(self.grant.research_id, self.position)
        self.assertEqual(self.model.read(ticket)["audit"]["status"], "UNKNOWN")

    def test_lost_ack_uses_original_numeric_bytes_for_response_and_metadata(self):
        self.route()
        settle = ModelDecisionStore.settle
        response = ProviderResponse.create({"coefficient": 1e20, "floor": -0.0},
                                           request_metadata={"price": 1e-20, "unit": -0.0})
        provider = Mock(return_value=response)

        def lost(*args):
            settle(*args)
            raise TaskStorageError("DATABASE_COMMIT_UNKNOWN")

        with patch.object(ModelDecisionStore, "settle", lost):
            result, _ = self.invoke(provider)
        self.assertEqual(canonical_json_bytes(result), canonical_json_bytes(response.decision))
        provider.assert_called_once()
        ticket = self.model.lookup(self.grant.research_id, self.position)
        saved = self.model.read(ticket)
        self.assertEqual(saved["response_sha"], saved["audit"]["response_sha"])
        self.assertEqual(canonical_json_bytes(saved["response"]["receipt"]["request_metadata"]),
                         canonical_json_bytes(response.receipt.request_metadata))

    def test_interrupted_reservation_rolls_back_evidence_and_budget(self):
        self.route()
        self.abort_reservation()
        self.assertEqual(self.totals()["in_flight"], 0)
        self.assertFalse(self.cli("budget")["blocked"])
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='model_context'"
            ),
            0,
        )

    def test_orphan_reservation_reports_call_id_without_implicit_settlement(self):
        self.route()
        ticket = self.interrupted()
        self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["status"], "IN_FLIGHT")

    def test_interrupted_model_call_has_no_audit_receipt(self):
        self.route()
        ticket = self.interrupted(position="before-audit")
        self.assertIsNone(self.model.read(ticket)["audit"])

    def test_interrupted_response_write_rolls_back_settlement(self):
        self.route()
        self.abort_settlement("model_response")

    def test_interrupted_audit_write_rolls_back_settlement(self):
        self.route()
        self.abort_settlement("model_audit")

    def test_crash_after_model_before_response_durable_keeps_unknown(self):
        self.route()
        provider = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.invoke(provider)
        self.interrupted()
        self.assertEqual(provider.call_count, 1)

    def test_sealed_response_recovers_unsettled_budget_without_new_call(self):
        self.route()
        ticket = self.replay()
        self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["status"], "OK")
        self.assertEqual(self.totals()["reported_output"], 2)

    def test_unsealed_valid_looking_response_never_settles_budget(self):
        self.route()
        ticket = self.reserve()
        with self.assertRaises(ValueError):
            self.model.settle(ticket, response={"result": "ok"})
        self.assertEqual(self.totals()["in_flight"], 1)
