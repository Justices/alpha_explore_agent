"""Regression contracts for campaign detail pagination."""


from tests.campaign_case import CampaignCase


class CampaignDetailPaginationTests(CampaignCase):
    def test_subtasks_are_returned_as_a_bounded_page(self):
        self.rotations(("demo","other","third"),1)
        self.assertEqual(len(self.page(limit=2)["rows"]),2)
        self.assertEqual(len(self.page(limit=2,offset=2)["rows"]),1)

    def test_unresolved_and_unselected_dataset_views_are_independently_paged(self):
        self.plan(("demo","other"))
        self.change(self.reserve())
        self.assertEqual(self.page(offset=1)["rows"],[])
        self.assertEqual(len(self.page(offset=1)["datasets"]),2)

    def test_selected_dataset_ids_are_paged(self):
        self.rotations(limit=2)
        self.assertEqual([self.page(limit=1,offset=n)["rows"][0]["batch_id"] for n in range(4)],["B1","B2","B3","B4"])

    def test_search_and_invalid_view_are_checked(self):
        self.plan()
        for opts in (dict(offset=-1),dict(limit=True),dict(limit=501)):
            with self.assertRaises(ValueError):
                self.page(**opts)
        with self.assertRaises(ValueError):
            self.reader.report("not-a-view")
