"""Regression contracts for field group isolation."""


from unittest.mock import patch

import requests

from alpha_research.integrations.brain.common import PlatformError
from tests.campaign_case import CampaignCase


class FieldGroupIsolationTests(CampaignCase):
    def test_qualification_read_failure_does_not_abort_healthy_dispatch_or_repost_on_resume(self):
        self.additional_groups = {"sibling": "z"}
        self.blocked()
        self.sibling()
        self.reopen()
        self.refuse(self.current())
        self.assertEqual(len(self.posts),1)

    def test_unknown_post_isolates_one_group_and_fills_other_slot(self):
        self.additional_groups = {"sibling": "z"}
        unknown=self.blocked()
        self.sibling()
        self.assertEqual(self.current()["attempt_id"],unknown["attempt_id"])
        self.assertEqual(self.attempts(),2)

    def test_resume_unknown_group_runs_saved_unsubmitted_sibling_once(self):
        self.additional_groups = {"other": "z"}
        self.blocked()
        ready=self.stage("z",key="other")
        self.reopen()
        self.groups.submit(self.grant,ready)
        self.refuse(ready)
        self.assertEqual(len(self.posts),1)

    def test_saved_readback_diagnosis_does_not_precede_queued_submission(self):
        self.additional_groups = {"sibling": "z"}
        self.submit()
        self.complete()
        self.again()
        self.sibling()
        self.assertEqual(self.current()["status"],"READ_BACK")
        self.assertEqual(self.attempts(),2)

    def test_no_new_submission_when_pending_groups_fill_quota(self):
        self.additional_groups = {"waiting": "z"}
        self.blocked(slots=1)
        self.refuse(self.stage("z",key="waiting"))
        self.assertFalse(self.posts)

    def test_existing_readers_start_even_when_original_markers_fill_quota(self):
        self.scenario(slots=1)
        self.groups.submit(self.grant,self.stage())
        self.complete()
        self.assertEqual(self.again()["status"],"READ_BACK")

    def test_sustained_connection_failure_still_blocks_sibling_submission(self):
        self.unsent()
        self.assertFalse(self.posts)
        self.assertEqual(self.current()["attempt_status"],"PROVEN_UNSENT")

    def test_completed_sibling_keeps_refilling_while_unknown_stays_occupied(self):
        self.additional_groups = {"sibling": "z"}
        self.blocked()
        self.sibling()
        self.complete()
        self.assertEqual(self.again("sibling")["status"],"READ_BACK")
        self.assertEqual(self.current()["attempt_status"],"UNKNOWN")

    def test_fresh_dispatch_aggregation_does_not_retry_unknown_in_same_run(self):
        self.blocked()
        for _ in range(2):self.assertEqual(self.again()["attempt_status"],"UNKNOWN")
        self.assertEqual(self.attempts(),1)

    def test_all_unknown_slots_block_replenishment_before_another_model_packet(self):
        self.additional_groups = {"two": "rank(z)", "three": "rank(rank(z))"}
        self.scenario(slots=2)
        with patch.object(self.client,"request",side_effect=requests.ReadTimeout()):
            for key,expr in [("one","z"),("two","rank(z)")]:self.assertEqual(self.groups.submit(self.grant,self.stage(expr,key=key))["attempt_status"],"UNKNOWN")
        self.refuse(self.stage("rank(rank(z))",key="three"))
        self.assertEqual(self.attempts(),2)

    def test_producer_does_not_collect_when_a_dispatcher_owns_the_readers(self):
        self.submit()
        self.assertEqual(self.current()["attempt_status"],"SUBMITTED")
        self.assertFalse(self.reads)
        self.assertEqual(self.results(),0)

    def test_consumer_confirms_remaining_capacity_before_producer_resumes(self):
        self.additional_groups = {"waiting": "z"}
        self.scenario(slots=1)
        self.groups.submit(self.grant,self.stage())
        waiting=self.stage("z",key="waiting")
        self.refuse(waiting)
        self.complete()
        self.again()
        self.assertEqual(self.groups.submit(self.grant,waiting)["attempt_status"],"SUBMITTED")

    def test_all_saved_children_validate_before_any_recovery_or_new_post(self):
        self.children(second="COMPLETE")
        self.alphas["/alphas/A"]["regular"]="changed"
        with self.assertRaises(PlatformError):self.again()
        self.assertEqual(self.results(),0)

    def test_read_only_inspection_of_unsubmitted_runtime_keeps_domain_intent_pending(self):
        self.charge()
        self.reopen()
        self.assertIsNotNone(self.current()["charged_at"])
        self.assertEqual(self.attempts(),0)

    def test_orphan_receipt_prevents_sibling_dispatch_and_parent_settlement(self):
        orphan=self.crash("receipt")
        self.refuse(orphan)
        self.assertEqual(self.results(),0)
