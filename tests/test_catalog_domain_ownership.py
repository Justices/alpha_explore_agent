"""Catalog categories use platform IDs regardless of label casing."""

import unittest

from alpha_research.domain.catalog import category_matches, dataset_category


class CatalogCategoryTests(unittest.TestCase):
    def test_category_identity_and_case_insensitive_selection(self):
        self.assertEqual(dataset_category({"id": "analyst", "name": "Analyst"}), "analyst")
        self.assertTrue(category_matches({"id": "analyst"}, "ANALYST"))
