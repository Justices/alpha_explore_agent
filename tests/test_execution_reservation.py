"""Regression contracts for execution reservation."""

import json

from alpha_research.errors import ResearchControlError
from alpha_research.state.fingerprint import fingerprint_json
from tests.grant_case import GrantCase


class NonExecutableReservationTests(GrantCase):
    def test_consumption_binds_both_grant_and_operator_approval(self):
        ack = self.consumed()
        for changes in ({}, {"operator_approval_id": "7" * 32}, {"grant_id": "c" * 32}):
            with self.subTest(changes=changes), self.assertRaises(ResearchControlError):
                self.consume(**changes)
            self.assertEqual(json.loads(self.observe()[0].ack), ack)
            self.assertFalse(self.observe()[1])

    def test_revocation_preserves_the_original_ack(self):
        self.service().initialize_schema()
        self.assertEqual(self.observe(), (None, False))
        ack = self.consume()
        self.service().revoke(self.claims["grant_id"])
        with self.assertRaises(ResearchControlError):
            self.consume()
        self.assertTrue(self.observe()[1])
        self.assertEqual(json.loads(self.observe()[0].ack), ack)

    def test_canonical_ledger_corruption_is_fatal(self):
        self.consumed()
        # Deliberate corruption requires a separate administrator fixture.
        import psycopg
        with psycopg.connect(self.authority) as db:
            db.execute("UPDATE research_authority.research_grant_consumptions SET ack_json=NULL")
        with self.assertRaises(ResearchControlError):
            self.consume()

    def test_missing_ledger_with_other_task_projection_requires_reconciliation(self):
        ack = self.consumed()
        ledger = self.spend()
        ledger.initialize_schema()
        with self.assertRaises(ResearchControlError):
            self.reserve(ledger, task_id="7" * 32, expected_grant_ack_sha256=fingerprint_json(ack))
