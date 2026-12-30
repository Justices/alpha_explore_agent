"""Regression contracts for field group isolation."""

from unittest.mock import patch

import requests

from alpha_research.integrations.brain.common import PlatformError
from tests.campaign_case import CampaignCase


class FieldGroupIsolationTests(CampaignCase):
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

    def test_unknown_request_blocks_sibling_when_only_slot_is_occupied(self):
        self.additional_groups = {"waiting": "z"}
        self.blocked(slots=1)
        self.refuse(self.stage("z", key="waiting"))
        self.assertFalse(self.posts)
        self.assertEqual(self.attempts(), 1)

    def test_completed_sibling_does_not_clear_or_repost_unknown_request(self):
        self.additional_groups = {"sibling": "z"}
        unknown = self.blocked()
        self.sibling()
        self.assertEqual(self.current()["attempt_id"], unknown["attempt_id"])
        self.assertEqual(self.attempts(), 2)
        self.complete()
        self.assertEqual(self.again("sibling")["status"], "READ_BACK")
        self.assertEqual(self.current()["attempt_status"], "UNKNOWN")
        self.reopen()
        self.refuse(self.current())
        self.assertEqual(len(self.posts), 1)

    def test_fresh_dispatch_aggregation_does_not_retry_unknown_in_same_run(self):
        self.blocked()
        self.assertEqual(self.occupied(), 2)
        for _ in range(2):self.assertEqual(self.again()["attempt_status"],"UNKNOWN")
        self.assertEqual(self.attempts(),1)

    def test_all_unknown_slots_block_replenishment_before_another_model_packet(self):
        self.additional_groups = {"two": "rank(z)", "three": "rank(rank(z))"}
        self.scenario(slots=2)
        with patch.object(self.client,"request",side_effect=requests.ReadTimeout()):
            for key,expr in [("one","z"),("two","rank(z)")]:self.assertEqual(self.groups.submit(self.grant,self.stage(expr,key=key))["attempt_status"],"UNKNOWN")
        self.refuse(self.stage("rank(rank(z))",key="three"))
        self.assertEqual(self.attempts(),2)

    def test_consumer_confirms_remaining_capacity_before_producer_resumes(self):
        self.additional_groups = {"waiting": "z"}
        self.scenario(slots=1)
        self.groups.submit(self.grant,self.stage())
        waiting=self.stage("z",key="waiting")
        self.refuse(waiting)
        self.complete()
        self.again()
        self.assertEqual(self.groups.submit(self.grant,waiting)["attempt_status"],"SUBMITTED")

    def test_any_mismatched_child_blocks_the_entire_readback(self):
        self.children(second="COMPLETE")
        for child, field, value in (("A", "regular", "changed"), ("Z", "id", "wrong")):
            detail = self.alphas["/alphas/" + child]
            with self.subTest(child=child), patch.dict(detail, {field: value}):
                with self.assertRaises(PlatformError):
                    self.again()
                self.assertEqual(self.results(), 0)
