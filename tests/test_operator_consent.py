"""Regression contracts for operator consent."""

from datetime import timedelta

from alpha_research.errors import ResearchControlError
from alpha_research.state.fingerprint import fingerprint_json
from tests.grant_case import GrantCase


class ExternalConsentTests(GrantCase):
    def test_expired_receipt_cannot_authorize_work(self):
        with self.assertRaises(ResearchControlError):
            self.verify(now=self.now + timedelta(minutes=11))

    def test_forged_handoff_cannot_create_a_consumption_receipt(self):
        self.service().initialize_schema()
        for field in ("task_id", "fixed_claims_sha256"):
            handoff = self.handoff()
            if field == "task_id":
                handoff["fixed_claims"][field] = "f" * 32
            else:
                handoff[field] = "e" * 64
            with self.subTest(field=field):
                with self.assertRaises(ResearchControlError):
                    self.service().consume_once(handoff, self.receipt, now=self.now)
                observed = self.observe()
                self.assertEqual(observed["status"], "NOT_FOUND")
                self.assertIsNone(observed["ack"])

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

    def test_duplicate_or_modified_reservation_preserves_original_cost(self):
        ledger = self.spend()
        ledger.initialize_schema()
        self.reserve(ledger)
        first = ledger.snapshot()
        self.assertEqual(first["committed_reservation_usd_micros"], 6000)
        for changes in ({}, {"worst_case_usd_micros": 6100}):
            with self.subTest(changes=changes), self.assertRaises(ResearchControlError):
                self.reserve(ledger, **changes)
            self.assertEqual(self.spend().snapshot(), first)

    def test_unknown_reservation_stays_charged_and_cannot_retry(self):
        ledger = self.spend()
        ledger.initialize_schema()
        self.reserve(ledger)
        ledger.mark_unknown("e" * 32)
        with self.assertRaises(ResearchControlError):
            self.reserve(self.spend())
        snapshot = self.spend().snapshot()
        self.assertEqual(snapshot["by_status"], {"UNKNOWN": 1})
        self.assertEqual(snapshot["committed_reservation_usd_micros"], 6000)
        self.assertFalse(self.verify()["automatic_retry_allowed"])
        self.assertFalse(self.release()["automatic_retry_allowed"])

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

    def test_wrong_ack_neither_charges_nor_reopens_a_grant(self):
        ack = self.consumed()
        ledger = self.spend()
        ledger.initialize_schema()
        with self.assertRaises(ResearchControlError):
            self.reserve(ledger, expected_grant_ack_sha256="0" * 64)
        self.assertEqual(ledger.snapshot()["reserved_attempts"], 0)
        self.assertEqual(self.observe()["ack"], ack)
        with self.assertRaises(ResearchControlError):
            self.consume()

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

    def test_consumption_grants_no_execution_authority(self):
        self.consumed()
        self.assertFalse(self.verify()["permission_to_dispatch"])
        ready = self.ready(receipt=self.receipt, trust_policy=self.operator_trust)
        self.assertFalse(ready["permission_to_dispatch"])
        self.assertFalse(self.production()["production_authorized"])
        self.assertFalse(self.release()["canary_live_enabled"])

    def test_gateway_does_not_accept_escrow_receipt(self):
        from alpha_research.integrations.brain.guarded_protocol import (
            guarded_request_allowed,
        )

        self.assertFalse(guarded_request_allowed("simulate_batch", {"escrow": self.ack}))
