"""Regression contracts for prestudy simulation queue."""


from unittest.mock import patch

import requests

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from tests.campaign_case import CampaignCase


class PrestudyQueueTests(CampaignCase):
    def test_faster_second_group_releases_one_slot_and_order_survives(self):
        self.first_diagnostic()
        self.assertEqual(self.attempts(),0)
        self.assertEqual(self.queue()["published_groups"],0)

    def test_unknown_keeps_one_slot_then_resumes_only_its_original_reader(self):
        group=self.first_diagnostic()
        with patch.object(self.client,"request",side_effect=requests.ReadTimeout()):self.assertEqual(self.groups.submit(self.grant,group)["attempt_status"],"UNKNOWN")
        self.reopen()
        self.refuse(group)

    def test_stop_drains_only_active_jobs_then_original_prefix_is_checked_before_new_posts(self):
        packet=self.first_diagnostic()
        self.writer.stop(self.task,reason="stop prestudy")
        self.refuse(packet)

    def test_mismatched_results_cannot_settle_another_probe(self):
        group=self.first_diagnostic()
        self.groups.submit(self.grant,group)
        self.complete(regular="other")
        with self.assertRaises(PlatformError):self.again()
        self.assertEqual(self.results(),0)

    def test_account_reservations_and_unresolved_occupancy_are_shared(self):
        self.blocked(slots=8)
        with self.assertRaises(TaskStorageError):self.claim(self.register(slots=1))
        self.assertEqual(self.occupied(),8)
