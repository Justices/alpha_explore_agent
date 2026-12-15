import unittest

from workbench.application.intelligence import WorkbenchIntelligence


class _Data:
    def categories(self, *, region, delay, universe, category=None, refresh=False):
        rows = [
            {"id": "cat-a", "name": "Category A", "dataset_count": 3,
             "datasets": [{"id": f"dataset-{n}", "name": f"Dataset {n}"} for n in range(1, 4)]},
            {"id": "cat-b", "name": "Category B", "dataset_count": 1,
             "datasets": [{"id": "dataset-4", "name": "Dataset 4"}]},
            {"id": "cat-c", "name": "Category C", "dataset_count": 0, "datasets": []},
        ]
        if category:
            rows = [row for row in rows if row["id"] == category]
        return {
            "kind": "categories", "source": "BRAIN",
            "scope": {"region": region, "delay": delay, "universe": universe},
            "observed_at": "2026-12-15T00:00:00Z", "cache_status": "fresh",
            "complete": True, "items": rows, "category_count": 3,
            "unique_dataset_count": 4, "uncategorized_count": 0,
            "taxonomy_status": "NOT_FOUND", "categories": [{"id": row["id"], "name": row["name"]} for row in rows],
            "datasets": [{"id": f"dataset-{n}", "name": f"Dataset {n}"} for n in range(1, 5)],
        }


class WorkbenchCategoryPaginationTests(unittest.TestCase):
    def setUp(self):
        self.service = object.__new__(WorkbenchIntelligence)
        self.service.data = _Data()
        self.scope = {"region": "USA", "delay": 1, "universe": "TOP3000"}

    def test_category_summary_page_does_not_return_nested_or_top_level_dataset_rows(self):
        result = self.service.category_structure(**self.scope, page=2, page_size=2)
        self.assertEqual(result["view"], "categories")
        self.assertEqual(result["total"], 3)
        self.assertEqual([row["id"] for row in result["items"]], ["cat-c"])
        self.assertNotIn("datasets", result)
        self.assertNotIn("categories", result)
        self.assertNotIn("datasets", result["items"][0])

    def test_selected_category_members_are_paged_independently(self):
        result = self.service.category_structure(
            **self.scope, category="cat-a", page=2, page_size=2,
        )
        self.assertEqual(result["view"], "category_members")
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["page"], 2)
        self.assertEqual([row["id"] for row in result["items"][0]["datasets"]], ["dataset-3"])
        self.assertNotIn("datasets", result)
        self.assertNotIn("categories", result)

    def test_category_search_and_sort_are_applied_before_pagination(self):
        result = self.service.category_structure(
            **self.scope, page=1, page_size=2, q="category", direction="desc",
        )
        self.assertEqual([row["id"] for row in result["items"]], ["cat-c", "cat-b"])


if __name__ == "__main__":
    unittest.main()
