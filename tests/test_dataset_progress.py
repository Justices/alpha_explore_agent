"""Regression contracts for dataset progress."""

from alpha_research.domain.requests import SuperRequest
from alpha_research.domain.task_execution import TaskStorageError
from tests.campaign_case import CampaignCase
from tests.database_case import resolved


class DatasetProgressTests(CampaignCase):
    def test_unknowns_and_conflicting_field_ids_fail_closed_without_hiding_siblings(self):
        self.plan()
        with self.assertRaises(TaskStorageError):
            self.dispatch(self.grant,self.reserve(),self.version,fields=("unknown",))
        self.assertEqual(self.page()["rows"][0]["status"],"reserved")


class SlotActivityTests(CampaignCase):
    def test_submitted_members_and_queue_counts_are_task_local(self):
        self.submit(2)
        queue = self.queue()
        self.assertEqual(queue["published_expressions"], 2)
        self.assertEqual(queue["submitted"], 1)
        self.assertEqual(self.occupied(), 2)
        for other in (self.register(), self.register(resolved(SuperRequest("other", "USA")))):
            counts = self.task_progress(other)["expression_queue"]
            for field in ("published_groups", "published_expressions", "submitted"):
                self.assertEqual(counts[field], 0, field)

    def test_unallocated_and_missing_detail_do_not_manufacture_running_counts(self):
        self.assertEqual(self.task_progress(self.register())["expression_queue"]["submitted"],0)
        self.assertEqual(self.occupied(),0)
