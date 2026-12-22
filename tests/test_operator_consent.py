"""Regression contracts for operator consent."""

from datetime import timedelta

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.authority.postgresql import authority_transaction
from alpha_research.state.fingerprint import fingerprint_json
from tests.grant_case import GrantCase


class ExternalConsentTests(GrantCase):
    def test_external_signature_never_authorizes_dispatch(self):
        report = self.verify()
        self.assertTrue(report["signature_verified"])
        self.assertFalse(report["permission_to_dispatch"])
        self.assertFalse(report["alpha_submission_authorized"])

    def test_signature_tampering_and_untrusted_issuer(self):
        with self.assertRaises(ResearchControlError):
            self.verify(dict(self.receipt, signature="invalid"))
        self.deny(issuer_id="untrusted")

    def test_revocation_and_time_enforced(self):
        with self.assertRaises(ResearchControlError):
            self.verify(trust=dict(self.operator_trust, revoked_grants=[self.claims["grant_id"]]))
        with self.assertRaises(ResearchControlError):
            self.verify(now=self.now + timedelta(minutes=11))

    def test_cost_scope_and_intent_binding(self):
        self.deny(max_total_cost_usd_micros=1)
        self.deny(request_sha256="0" * 64)
        self.deny(scope=dict(self.claims["scope"], universe="OTHER"))

    def test_atomic_reservation_once_not_dispatch(self):
        self.consumed()
        with self.assertRaises(ResearchControlError):
            self.consume()
        self.assertFalse(self.observe()["dispatch_authorized"])

    def test_grant_replay_on_different_task_refused(self):
        other = self.another_task(objective="another")
        with self.assertRaises(ResearchControlError):
            self.verify(task_id=other["task_id"])

    def test_same_operator_approval_cannot_fund_another_grant(self):
        self.consumed()
        with self.assertRaises(ResearchControlError):
            self.consume(grant_id="d" * 32)

    def test_dispatch_audit_keeps_signed_reservation_non_executable(self):
        self.consumed()
        self.assertFalse(
            self.ready(receipt=self.receipt, trust_policy=self.operator_trust)["permission_to_dispatch"]
        )

    def test_authority_writer_rejects_research_schema(self):
        with self.assertRaises(ResearchControlError):
            with authority_transaction(self.dsn + " user=postgres", write=True):
                self.fail("authority scope crossed research boundary")

    def test_crash_after_canonical_index_refuses_replay(self):
        first = self.consumed()
        with self.assertRaises(ResearchControlError):
            self.consume()
        self.assertEqual(first, self.observe()["ack"])

    def test_missing_index_and_projection_drift_fail_closed(self):
        self.service().initialize_schema()
        handoff = self.handoff()
        handoff["fixed_claims"]["task_id"] = "f" * 32
        with self.assertRaises(ResearchControlError):
            self.service().consume_once(handoff, self.receipt, now=self.now)
        self.assertIsNone(self.observe()["ack"])

    def test_concurrent_reservation_has_single_winner(self):
        self.contest()

    def test_stop_and_mock_marker_are_rejected(self):
        self.service().initialize_schema()
        self.stop()
        with self.assertRaises(ResearchControlError):
            self.service(arm=True).consume_once(self.handoff(), self.receipt, now=self.now)

    def test_escrow_requires_consent_reservation(self):
        self.service().initialize_schema()
        ledger = self.spend()
        ledger.initialize_schema()
        with self.assertRaises(ResearchControlError):
            self.reserve(ledger, expected_grant_ack_sha256="1" * 64)

    def test_escrow_binds_evidence_and_never_posts(self):
        ack = self.consumed()
        ledger = self.spend()
        ledger.initialize_schema()
        self.reserve(ledger, expected_grant_ack_sha256=fingerprint_json(ack))
        self.assertFalse(ledger.snapshot()["permission_to_dispatch"])

    def test_escrow_rejects_incomplete_task_step_state(self):
        self.runner.stop(self.task, reason="stopped")
        with self.assertRaises(ResearchControlError):
            self.handoff()

    def test_escrow_is_one_shot(self):
        ledger = self.spend()
        ledger.initialize_schema()
        self.reserve(ledger)
        with self.assertRaises(ResearchControlError):
            self.reserve(ledger)

    def test_escrow_canonical_first_crash_blocks_replay(self):
        ledger = self.spend()
        ledger.initialize_schema()
        self.reserve(ledger)
        ledger.mark_unknown("e" * 32)
        with self.assertRaises(ResearchControlError):
            self.reserve(self.spend())
        self.assertEqual(ledger.snapshot()["by_status"], {"UNKNOWN": 1})

    def test_escrow_concurrent_reservations_single_winner(self):
        from concurrent.futures import ThreadPoolExecutor

        self.spend().initialize_schema()

        def attempt(i):
            try:
                self.reserve(self.spend())
                return True
            except ResearchControlError:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(attempt, range(2)), [True, False])

    def test_escrow_detects_tampered_projection(self):
        self.consumed()
        ledger = self.spend()
        ledger.initialize_schema()
        with self.assertRaises(ResearchControlError):
            self.reserve(ledger, expected_grant_ack_sha256="0" * 64)
        self.assertEqual(ledger.snapshot()["reserved_attempts"], 0)

    def test_escrow_rejects_preexisting_model_call(self):
        ledger = self.spend()
        ledger.initialize_schema()
        self.reserve(ledger)
        with self.assertRaises(ResearchControlError):
            self.reserve(ledger, worst_case_usd_micros=6100)

    def test_stop_activated_inside_transaction_blocks_write(self):
        ledger = self.spend(arm=True)
        ledger.initialize_schema()
        self.stop()
        with self.assertRaises(ResearchControlError):
            self.reserve(ledger)
        self.assertEqual(ledger.snapshot()["reserved_attempts"], 0)

    def test_budget_changes_after_escrow_force_reconciliation(self):
        ledger = self.spend()
        ledger.initialize_schema()
        self.reserve(ledger)
        with self.assertRaises(ResearchControlError):
            self.spend(cap=20000).initialize_schema()

    def test_missing_index_never_means_new_escrow(self):
        self.consumed()
        ledger = self.spend()
        ledger.initialize_schema()
        self.reserve(ledger)
        with self.assertRaises(ResearchControlError):
            self.reserve(self.spend())
        self.assertEqual(ledger.snapshot()["reserved_attempts"], 1)

    def test_tampered_intent_blocks_existing_escrow(self):
        self.service().initialize_schema()
        handoff = self.handoff()
        handoff["fixed_claims_sha256"] = "e" * 64
        with self.assertRaises(ResearchControlError):
            self.service().consume_once(handoff, self.receipt, now=self.now)
        self.assertEqual(self.observe()["status"], "NOT_FOUND")

    def test_readonly_recovery_audit_classifies_local_escrow(self):
        ledger = self.spend()
        ledger.initialize_schema()
        self.reserve(ledger)
        first = ledger.snapshot()
        self.assertEqual(first, self.spend().snapshot())
        self.assertEqual(first["committed_reservation_usd_micros"], 6000)

    def test_posting_and_unknown_are_never_resubmitted(self):
        ledger = self.spend()
        ledger.initialize_schema()
        self.reserve(ledger)
        ledger.mark_unknown("e" * 32)
        self.assertEqual(self.spend().snapshot()["committed_reservation_usd_micros"], 6000)
        self.assertFalse(self.verify()["automatic_retry_allowed"])

    def test_corrupt_intent_is_never_treated_as_postable(self):
        self.deny(operation="brain_simulation")
        self.deny(allow_brain_simulation=True)

    def test_full_offline_evidence_does_not_complete_production_gate(self):
        self.consumed()
        self.assertFalse(self.production()["production_authorized"])
        self.assertFalse(self.release()["canary_live_enabled"])

    def test_consent_tamper_propagates_into_release_reconciliation(self):
        self.deny(request_sha256="9" * 64)
        self.assertFalse(self.production()["production_authorized"])

    def test_gateway_does_not_accept_escrow_receipt(self):
        from alpha_research.integrations.brain.guarded_protocol import (
            guarded_request_allowed,
        )

        self.assertFalse(guarded_request_allowed("simulate_batch", {"escrow": self.ack}))
