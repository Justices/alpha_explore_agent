import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alpha_research.application.queries.service import QueryService


class _CampaignRepository:
    summary_path = None

    def __init__(self, workspace, records):
        self.workspace = workspace

    def load(self, campaign_id):
        return self.summary_path.with_name(f"{campaign_id}_campaign.json"), None


class ResearchSummaryPaginationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        self.summary_path = root / "campaign.json"
        self.summary_path.with_name("campaign-1_summary.json").write_text(json.dumps({
            "campaign_id": "campaign-1",
            "research_funnel_totals": {"attempt_count": 5},
            "research_attempts": [
                {"attempt": n, "dataset_id": f"dataset-{n}", "attempt_status": "COMPLETED"}
                for n in range(1, 6)
            ],
        }), encoding="utf-8")
        _CampaignRepository.summary_path = self.summary_path
        self.service = QueryService(root=root)

    def _query(self, **kwargs):
        with patch("alpha_research.application.queries.service.CampaignRepository", _CampaignRepository), \
             patch("alpha_research.application.queries.service.ResearchRecordStore", lambda workspace: object()):
            return self.service.campaign_summary("campaign-1", "", **kwargs)

    def test_returns_latest_attempts_as_a_bounded_page(self):
        result = self._query(page=1, page_size=2)
        self.assertEqual([row["attempt"] for row in result["research_attempts"]], [5, 4])
        self.assertEqual(result["research_attempts_total"], 5)
        self.assertEqual(result["research_attempts_page"], {
            "page": 1, "page_size": 2, "total": 5, "total_pages": 3,
        })

    def test_search_filters_before_pagination(self):
        result = self._query(page=1, page_size=2, q="dataset-2", direction="desc")
        self.assertEqual([row["attempt"] for row in result["research_attempts"]], [2])
        self.assertEqual(result["research_attempts_total"], 1)

    def test_rejects_invalid_summary_and_attempts_shape(self):
        for value in ([], None, {"research_attempts": {}}, {"research_attempts": ""}):
            with self.subTest(value=value):
                self.summary_path.with_name("campaign-1_summary.json").write_text(
                    json.dumps(value), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self._query()

    def test_rejects_invalid_page_and_search_contract(self):
        with self.assertRaises(ValueError):
            self._query(page=0, page_size=20)
        with self.assertRaises(ValueError):
            self._query(page=1, page_size=20, direction="sideways")


if __name__ == "__main__":
    unittest.main()
