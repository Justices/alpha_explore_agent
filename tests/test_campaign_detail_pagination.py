"""Regression contracts for campaign detail pagination."""

from tests.campaign_case import CampaignCase


class CampaignDetailPaginationTests(CampaignCase):
    def test_dataset_rotations_paginate_all_first_round_visits(self):
        rows = self.rotations(("demo", "other", "third"), 1)
        self.assertEqual({r["dataset_id"] for r in rows}, {"demo", "other", "third"})
        self.assertTrue(all(r["round_no"] == 1 for r in rows))
        self.assertEqual(len(self.page(limit=2)["rows"]), 2)
        self.assertEqual(len(self.page(limit=2, offset=2)["rows"]), 1)

    def test_empty_batch_page_still_exposes_unexamined_dataset(self):
        self.plan(("demo", "other"))
        first = self.reserve()
        self.change(first)
        self.assertEqual(len(self.page()["rows"]), 1)
        self.assertEqual(len(self.page()["datasets"]), 2)
        self.assertEqual(self.page(offset=1)["rows"], [])
        self.assertEqual(len(self.page(offset=1)["datasets"]), 2)
        self.assertNotEqual(self.reserve(2)["dataset_id"], first["dataset_id"])

    def test_paging_keeps_batch_order_across_dataset_rounds(self):
        rows = self.rotations(limit=2)
        self.assertEqual([row["round_no"] for row in rows], [1, 1, 2, 2])
        self.assertEqual([self.page(limit=1, offset=n)["rows"][0]["batch_id"] for n in range(4)],
                         ["B1", "B2", "B3", "B4"])

    def test_search_and_invalid_view_are_checked(self):
        self.plan()
        for opts in (dict(offset=-1),dict(limit=True),dict(limit=501)):
            with self.assertRaises(ValueError):
                self.page(**opts)
        with self.assertRaises(ValueError):
            self.reader.report("not-a-view")
