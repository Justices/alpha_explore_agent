"""Grant ledger admission and isolation."""

from datetime import timedelta

from alpha_research.errors import ResearchControlError
from alpha_research.state.fingerprint import canonical_json_bytes
from tests.grant_case import GrantCase


class ResearchOnlyGrantTests(GrantCase):
    def test_service_rejects_invalid_scope_binding_signature_and_cost_limits(self):
        ledger = self.service()
        ledger.initialize_schema()
        handoff = self.handoff()
        for changes in (
            {"issued_at": (self.now + timedelta(minutes=1)).isoformat()},
            {"expires_at": (self.now - timedelta(seconds=1)).isoformat()},
            {"expires_at": (self.now + timedelta(hours=2)).isoformat()},
            {"operation": "brain_simulation"}, {"issuer_id": "untrusted"},
            {"allow_brain_simulation": True}, {"allow_alpha_submission": True},
            {"max_model_calls": True}, {"max_reported_tokens": False}, {"schema_version": True},
            {"currency": "EUR"}, {"price_evidence_sha256": "invalid"},
            {"max_total_cost_usd_micros": 11_999}, {"max_total_cost_usd_micros": True},
            {"max_total_cost_usd_micros": 100_000_001},
            {"max_reported_tokens": 3999},
        ):
            receipt = self.issue(**changes)
            with self.subTest(changes=changes), self.assertRaises(ResearchControlError):
                ledger.consume_once(self.handoff(receipt), receipt, now=self.now)
        for changes in ({"scope": dict(self.claims["scope"], region="CHN")},
                        {"task_id": "f" * 32}, {"model_profile_sha256": "a" * 64}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ResearchControlError, "handoff"):
                ledger.consume_once(handoff, self.issue(**changes), now=self.now)
        with self.assertRaisesRegex(ResearchControlError, "signature"):
            ledger.consume_once(handoff, dict(self.receipt, signature="bad"), now=self.now)
        self.assertEqual(self.observe(), (None, False))

    def test_revoked_or_untrusted_issuer_never_consumes(self):
        self.service().initialize_schema()
        for trust in (dict(self.operator_trust, revoked_grants=[self.claims["grant_id"]]),
                      dict(self.operator_trust, issuers={})):
            with self.subTest(trust=tuple(trust["issuers"])), self.assertRaisesRegex(ResearchControlError, "signature"):
                self.service(trust=trust).consume_once(self.handoff(), self.receipt, now=self.now)
        self.assertEqual(self.observe(), (None, False))

    def test_signed_token_limit_checked_without_rewriting_receipt(self):
        receipt = self.issue(max_reported_tokens=4000)
        original = canonical_json_bytes(receipt)
        self.service().verify_grant(self.handoff(receipt), receipt, self.now)
        self.assertEqual(canonical_json_bytes(receipt), original)

    def test_authority_transactions_never_accept_the_research_database(self):
        from alpha_research.orchestration.authority.postgresql import authority_transaction

        for options in ({}, {"write": True}, {"initialize": True}):
            with self.subTest(options=options), self.assertRaises(ResearchControlError):
                with authority_transaction(self.dsn + " user=postgres", **options):
                    self.fail("research database accepted as authority")

    def test_two_concurrent_local_claims_cannot_consume_twice(self):
        self.contest(distinct=True)
