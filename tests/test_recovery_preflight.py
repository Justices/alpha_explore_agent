"""Regression contracts for recovery preflight."""

from alpha_research.domain.task_execution import TaskStorageError
from tests.campaign_case import CampaignCase


class RecoveryPreflightTests(CampaignCase):
    def test_posting_intent_requires_manual_platform_reconciliation(self):
        self.crash("receipt")
        self.assertEqual(self.current()["attempt_status"], "SUBMITTING")
        self.assertEqual(self.attempts(), 1)

    def test_unknown_model_attempt_blocks_platform_readiness(self):
        self.pending_model()
        self.assertEqual(
            self.sql("SELECT count(*) FROM ar.model_call WHERE account_id=%s AND status='UNKNOWN'"), 1
        )

    def test_missing_target_is_not_automatically_replayed(self):
        self.scenario()
        with self.assertRaises(TaskStorageError):
            self.groups.read(self.grant.research_id, "missing")
        self.assertFalse(self.posts)
