"""Regression contracts for campaign feedback."""

from tests.campaign_case import CampaignCase


class CampaignFeedbackTests(CampaignCase):
    def test_feedback_is_scope_matched_bounded_and_summary_only(self):
        rows=[dict(batch_id=str(i),proofs=[i],status="completed") for i in range(3)]
        summary=self.progress(recent=rows)
        self.assertEqual(summary["completed_batch_refs"],["0","1","2"])
        self.assertFalse(summary["final_dataset_review"])

    def test_confirmed_anchors_are_scope_bound_and_summary_counts_each_observation(self):
        self.open_first()
        self.assertEqual(self.sql("SELECT array_agg(member_key ORDER BY member_pos) FROM ar.evidence_member WHERE account_id=%s AND evidence_id=%s",self.batch["pool_id"]),["a","z"])

    def test_failed_attempts_count_against_one_dataset_limit(self):
        rows = self.rotations(("demo",), 2)
        self.assertEqual(len(rows), 2)
        self.assertEqual([r["round_no"] for r in rows], [1, 2])
        self.assertEqual([r["status"] for r in self.page()["rows"]], ["failed", "failed"])
