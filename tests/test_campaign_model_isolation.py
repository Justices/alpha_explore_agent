"""Regression contracts for campaign model isolation."""


from uuid import uuid4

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

    def test_batch_failure_keeps_its_reservation_and_siblings_run_through_their_limits(self):
        rows=self.rotations()
        self.assertEqual([r["round_no"] for r in rows],[1,1,2,2])

    def test_attribution_only_uses_original_receipts_and_skips_the_blocked_dataset(self):
        state=dict(items=[{"dataset_id":"a"},{"dataset_id":"b"}],completed=[{"item_index":0},{"item_index":1}],dataset_blocks={"a":"unresolved"})
        self.assertEqual(completed_item_indexes(state),{1})

    def test_prior_round_blocked_before_planning_can_resume_once_without_forgiving_failures(self):
        resumed=self.restart(held=True)
        self.assertEqual(resumed["attempt_no"],1)
        self.assertIsNotNone(resumed["started_at"])

    def test_restart_preserves_unsettled_active_plan_and_origin_even_before_submission(self):
        resumed=self.restart()
        self.assertEqual(resumed["pool_id"],self.batch["pool_id"])
        self.assertEqual(len(self.page()["rows"]),1)

    def test_unknown_post_inside_a_field_queue_does_not_release_its_account_slot(self):
        self.loss()
        self.assertEqual(self.queue()["unresolved"],1)
        self.assertEqual(self.occupied(),2)

    def test_global_policy_failure_still_stops_before_siblings(self):
        with self.assertRaises(ValueError):
            self.register(governance=dict(POLICY,failover="auto"))
        self.assertEqual(self.reader.waiting(),[])

    def test_unverified_owner_and_unknown_remain_global_barriers(self):
        self.wrong_lease(execution_id=uuid4().hex)
        self.assertEqual(self.attempts(),0)
