"""Manual Alpha projection; Agent contracts use the database browser tests."""
import unittest

from alpha_research.application.queries.alpha_results import alpha_page, manual_items


class ManualAlphaResultPageTests(unittest.TestCase):
    def test_manual_source_is_independent_and_bounds_are_validated(self):
        records = {"cases": [{"id": "c", "region": "USA", "workflow": "regular"}],
                   "alphas": [{"id": "a", "caseId": "c", "name": "manual", "metrics": {"sharpe": 0}}]}
        rows = manual_items(records)
        self.assertEqual(alpha_page(rows, filters={"minSharpe": "0"})["total"], 1)
        for value in ("nan", "inf", "invalid"):
            with self.assertRaises(ValueError):
                alpha_page(rows, filters={"minSharpe": value})
        with self.assertRaises(ValueError):
            alpha_page(rows, ids=["1", "2", "3", "4", "5"])

        for ids in ([[1]], [{"bad": "id"}], ["A000", "A000"]):
            with self.assertRaises(ValueError):
                alpha_page(rows, ids=ids)
