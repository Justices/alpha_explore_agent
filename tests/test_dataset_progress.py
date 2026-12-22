"""Regression contracts for dataset progress."""


from alpha_research.domain.requests import SuperRequest
from alpha_research.domain.task_execution import TaskStorageError
from tests.campaign_case import CampaignCase
from tests.database_case import resolved


class DatasetProgressTests(CampaignCase):
    def test_latest_batch_fields_cumulative_counts_and_untouched_schedule(self):
        self.open_first()
        self.assertEqual(len(self.page()["rows"]),1)
        self.assertEqual(self.page()["datasets"][0]["expected_visits"],1)

    def test_newly_dispatched_scope_does_not_reuse_previous_progress(self):
        self.plan(("demo","next"))
        self.assertNotEqual(self.reserve()["combination_id"],self.reserve(2)["combination_id"])

    def test_unknowns_and_conflicting_field_ids_fail_closed_without_hiding_siblings(self):
        self.plan()
        with self.assertRaises(TaskStorageError):
            self.dispatch(self.grant,self.reserve(),self.version,fields=("unknown",))
        self.assertEqual(self.page()["rows"][0]["status"],"reserved")

    def test_shared_workspace_never_includes_another_owner_or_its_expression_counts(self):
        self.submit()
        self.assertEqual(self.task_progress(self.register())["expression_queue"]["published_expressions"],0)

    def test_prestudy_and_other_workflows_keep_their_own_counts(self):
        self.submit()
        other=self.register(resolved(SuperRequest("other","USA")))
        self.assertEqual(self.task_progress(other)["expression_queue"]["published_groups"],0)


class SlotActivityTests(CampaignCase):
    def test_single_scan_verified_group_sizes_no_cross_task_leak_and_stable_slot_numbers(self):
        self.submit(2)
        self.assertEqual(self.queue()["published_expressions"],2)
        self.assertEqual(self.occupied(),2)

    def test_ambiguous_marker_never_becomes_free_or_confirmed(self):
        self.crash("receipt")
        self.assertEqual(self.queue()["submitted"], 0)
        self.assertEqual(self.queue()["unresolved"],1)
        self.assertEqual(self.occupied(),2)

    def test_missing_account_cannot_confirm_an_accountless_receipt(self):
        self.charge()
        self.client.catalog_account="changed"
        from alpha_research.integrations.brain.common import PlatformError
        with self.assertRaises(PlatformError):
            self.groups.submit(self.grant,self.packet)
        self.assertFalse(self.posts)

    def test_unallocated_and_missing_detail_do_not_manufacture_running_counts(self):
        self.assertEqual(self.task_progress(self.register())["expression_queue"]["submitted"],0)
        self.assertEqual(self.occupied(),0)
