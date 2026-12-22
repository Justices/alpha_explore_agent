"""Regression contracts for approval review."""


from datetime import timedelta

from alpha_research.errors import ResearchControlError
from tests.grant_case import GrantCase


class ApprovalReviewTests(GrantCase):
    def test_signed_review_is_single_use_but_never_execution_authority(self):
        self.consumed()
        with self.assertRaises(ResearchControlError):
            self.consume()
        self.assertFalse(self.verify()["permission_to_dispatch"])

    def test_completed_review_never_unlocks_production_adapter(self):
        self.consumed()
        self.assertFalse(self.production()["production_authorized"])

    def test_reject_tampered_approval_scope_and_model(self):
        self.deny(scope=dict(self.claims["scope"],region="EUR"))
        self.deny(model_profile_sha256="f"*64)

    def test_reject_expired_future_bad_permissions_and_bad_budget(self):
        self.deny(expires_at=(self.now-timedelta(seconds=1)).isoformat())
        self.deny(issued_at=(self.now+timedelta(seconds=2)).isoformat())
        self.deny(allow_alpha_submission=True)
        self.deny(max_model_calls=3)

    def test_new_approval_id_cannot_reconsume_same_task(self):
        self.consumed()
        with self.assertRaises(ResearchControlError):
            self.consume(operator_approval_id="7"*32)

    def test_secondary_record_failure_does_not_reopen_task_review(self):
        ack=self.consumed()
        ledger=self.spend()
        ledger.initialize_schema()
        with self.assertRaises(ResearchControlError):
            self.reserve(ledger,expected_grant_ack_sha256="f"*64)
        self.assertEqual(self.observe()["ack"],ack)
        with self.assertRaises(ResearchControlError):
            self.consume()

    def test_first_write_crash_fences_id_and_task_atomically(self):
        self.consumed()
        self.assertEqual(self.observe()["status"],"CONSUMED_ONCE")
        with self.assertRaises(ResearchControlError):
            self.consume(grant_id="c"*32)

    def test_review_inspector_distinguishes_complete_and_incomplete_projections(self):
        self.service().initialize_schema()
        self.assertEqual(self.observe()["status"],"NOT_FOUND")
        self.consume()
        self.assertEqual(self.observe()["status"],"CONSUMED_ONCE")
        self.service().revoke(self.claims["grant_id"])
        self.assertEqual(self.observe()["status"],"REVOKED")

    def test_independent_tasks_have_separate_review_reservations(self):
        second=self.another_task(objective="other")
        next_claims=self.preview(task_id=second["task_id"])["fixed_claims"]
        self.assertNotEqual(next_claims["task_id"],self.task_id)
        self.assertNotEqual(next_claims["proposal_sha256"],self.claims["proposal_sha256"])
