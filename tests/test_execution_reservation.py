"""Regression contracts for execution reservation."""

from uuid import uuid4

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.authority.postgresql import authority_transaction
from alpha_research.state.fingerprint import fingerprint_json
from tests.grant_case import GrantCase


class NonExecutableReservationTests(GrantCase):
    def test_reservation_is_non_executable_and_single_use(self):
        ack = self.consumed()
        with self.assertRaises(ResearchControlError):
            self.consume()
        self.assertEqual(self.observe()["ack"], ack)
        self.assertFalse(self.observe()["dispatch_authorized"])

    def test_interrupted_projection_rejects_replay(self):
        self.consumed()
        self.service().revoke(self.claims["grant_id"])
        with self.assertRaises(ResearchControlError):
            self.consume()
        self.assertIsNotNone(self.observe()["ack"])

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

    def test_unindexed_task_projection_requires_reconciliation(self):
        with self.assertRaises(ResearchControlError):
            self.preview(task_id=uuid4().hex)
        self.assertFalse(self.ready()["permission_to_dispatch"])

    def test_authority_initialization_rejects_research_database(self):
        with self.assertRaises(ResearchControlError):
            with authority_transaction(self.dsn + " user=postgres", initialize=True):
                self.fail("research database accepted as authority")
