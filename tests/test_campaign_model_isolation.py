"""Regression contracts for campaign model isolation."""

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.workflows.regular.campaign.contracts import (
    completed_item_indexes,
)
from tests.campaign_case import CampaignCase
from tests.database_case import POLICY


class CampaignModelIsolationTests(CampaignCase):
    def test_known_inflight_preserves_ownership_and_uncharged_positions_across_rounds(self):
        model,req,task,grant,batch=self.model_session()
        ticket=model.reserve(grant,batch,req,position="analysis")
        with self.assertRaises(TaskStorageError):
            self.schedule.change(grant,batch,status="failed",reason="pending")
        self.assertEqual(model.lookup(grant.research_id,"analysis")["call_id"],ticket["call_id"])

    def test_attribution_only_uses_original_receipts_and_skips_the_blocked_dataset(self):
        state=dict(items=[{"dataset_id":"a"},{"dataset_id":"b"}],completed=[{"item_index":0},{"item_index":1}],dataset_blocks={"a":"unresolved"})
        self.assertEqual(completed_item_indexes(state),{1})

    def test_pending_model_keeps_sibling_in_first_round(self):
        self.open_first(datasets=("demo", "other"))
        self.change(self.batch, "pending", "model")
        self.assertEqual(self.reserve(2)["round_no"], 1)

    def test_prior_round_blocked_before_planning_can_resume_once_without_forgiving_failures(self):
        resumed=self.restart(held=True)
        self.assertEqual(resumed["attempt_no"],1)
        self.assertIsNotNone(resumed["started_at"])

    def test_global_policy_failure_still_stops_before_siblings(self):
        with self.assertRaises(ValueError):
            self.register(governance=dict(POLICY,failover="auto"))
        self.assertEqual(self.reader.waiting(),[])
