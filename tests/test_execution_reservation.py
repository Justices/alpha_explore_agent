"""Regression contracts for execution reservation."""

from alpha_research.errors import ResearchControlError
from alpha_research.state.fingerprint import fingerprint_json
from tests.grant_case import GrantCase


class NonExecutableReservationTests(GrantCase):
    def test_consumption_binds_both_grant_and_operator_approval(self):
        ack = self.consumed()
        self.assertEqual(self.observe()["status"], "CONSUMED_ONCE")
        for changes in ({}, {"operator_approval_id": "7" * 32}, {"grant_id": "c" * 32}):
            with self.subTest(changes=changes), self.assertRaises(ResearchControlError):
                self.consume(**changes)
            self.assertEqual(self.observe()["ack"], ack)
            self.assertFalse(self.observe()["dispatch_authorized"])

    def test_revocation_preserves_the_original_ack(self):
        self.service().initialize_schema()
        self.assertEqual(self.observe()["status"], "NOT_FOUND")
        ack = self.consume()
        self.assertEqual(self.observe()["status"], "CONSUMED_ONCE")
        self.service().revoke(self.claims["grant_id"])
        with self.assertRaises(ResearchControlError):
            self.consume()
        self.assertEqual(self.observe()["status"], "REVOKED")
        self.assertEqual(self.observe()["ack"], ack)

    def test_canonical_ledger_corruption_is_fatal(self):
        self.consumed()
        # Deliberate corruption requires a separate administrator fixture.
        import psycopg
        with psycopg.connect(self.authority) as db:
            db.execute("UPDATE research_authority.research_grant_consumptions SET ack_json=NULL")
        with self.assertRaises(ResearchControlError):
            self.consume()

    def test_missing_canonical_ledger_with_orphan_requires_manual_review(self):
        ledger = self.spend()
        ledger.initialize_schema()
        with self.assertRaises(ResearchControlError):
            self.reserve(ledger, expected_grant_ack_sha256=fingerprint_json(self.ack))
        self.assertEqual(ledger.snapshot()["reserved_attempts"], 0)

    def test_missing_ledger_with_other_task_projection_requires_reconciliation(self):
        ack = self.consumed()
        ledger = self.spend()
        ledger.initialize_schema()
        with self.assertRaises(ResearchControlError):
            self.reserve(ledger, task_id="7" * 32, expected_grant_ack_sha256=fingerprint_json(ack))
