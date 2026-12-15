import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alpha_research.application.queries.service import QueryService


class _CampaignRepository:
    saved = None
    path = None

    def __init__(self, workspace, records):
        self.workspace = workspace

    def load(self, campaign_id):
        return self.path, self.saved


class CampaignDetailPaginationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        _CampaignRepository.path = Path(self.temp.name) / "campaign.json"
        _CampaignRepository.saved = {
            "campaign_id": "campaign-1",
            "request": {"dataset_ids": ["dataset-1", "dataset-2", "dataset-3"]},
            "subtasks": [
                {"dataset_id": f"dataset-{n}", "status": "COMPLETED", "item_index": n}
                for n in range(1, 6)
            ],
            "plan": {
                "unresolved": [{"dataset_id": "dataset-2", "reason": "pending"}],
                "unselected_dataset_ids": ["dataset-6", "dataset-7", "dataset-8"],
            },
        }
        self.service = QueryService(root=Path(self.temp.name))

    def _query(self, **kwargs):
        with patch("alpha_research.application.queries.service.CampaignRepository", _CampaignRepository), \
             patch("alpha_research.application.queries.service.ResearchRecordStore", lambda workspace: object()):
            return self.service.campaign_detail("campaign-1", "", **kwargs)

    def test_subtasks_are_returned_as_a_bounded_page(self):
        result = self._query(view="subtasks", page=2, page_size=2)
        self.assertEqual([row["dataset_id"] for row in result["items"]], ["dataset-3", "dataset-4"])
        self.assertEqual(result["total"], 5)
        self.assertEqual(result["total_pages"], 3)

    def test_unresolved_and_unselected_dataset_views_are_independently_paged(self):
        unresolved = self._query(view="unresolved", page=1, page_size=10)
        unselected = self._query(view="unselected_datasets", page=2, page_size=2)
        self.assertEqual(unresolved["items"][0]["reason"], "pending")
        self.assertEqual([row["dataset_id"] for row in unselected["items"]], ["dataset-8"])

    def test_selected_dataset_ids_are_paged(self):
        result = self._query(view="selected_datasets", page=2, page_size=2)
        self.assertEqual([row["dataset_id"] for row in result["items"]], ["dataset-3"])
        self.assertEqual(result["total"], 3)

    def test_search_and_invalid_view_are_checked(self):
        result = self._query(view="subtasks", page=1, page_size=10, q="dataset-5")
        self.assertEqual([row["dataset_id"] for row in result["items"]], ["dataset-5"])
        with self.assertRaises(ValueError):
            self._query(view="all")


if __name__ == "__main__":
    unittest.main()
