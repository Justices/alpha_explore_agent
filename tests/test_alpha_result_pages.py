import unittest

from alpha_research.application.queries.alpha_results import (
    agent_items,
    alpha_page,
    manual_items,
    merge_pool_entries,
)
from tests.postgresql_instance import checkpoint_evidence


class AlphaResultPageTests(unittest.TestCase):
    def setUp(self):
        self.entries = [{"alpha_id": f"A{i:03d}", "candidate_id": f"C{i:03d}",
                         "candidate_status": "CANDIDATE", "preferred_status": "PENDING_PREFERRED",
                         "latest_updated_at": "2026-12-15", "latest_policy_sha256": "a" * 64,
                         "latest_evidence_sha256": "b" * 64} for i in range(41)]
        self.evidence = [{"alpha_id": row["alpha_id"], "candidate_id": row["candidate_id"],
                          "policy_sha256": "a" * 64, "evidence_sha256": "b" * 64,
                          "region": "USA", "workflow": "regular", "metrics": {"sharpe": i}}
                         for i, row in enumerate(self.entries)]
        self.pool = {"status": "available", "entries": self.entries}
        saved=checkpoint_evidence(pool=self.pool,evidence=self.evidence)
        self.pool,self.evidence=saved["pool"],saved["evidence"]

    def test_filter_and_page_full_inventory_not_first_window(self):
        rows = agent_items(self.pool, self.evidence, [])
        page = alpha_page(rows, filters={"minSharpe": "20"}, page=2, page_size=20)
        self.assertEqual(page["total"], 21)
        self.assertEqual([row["id"] for row in page["items"]], ["A040"])
        self.assertEqual(page["options"]["regions"], ["USA"])
        selected = alpha_page(rows, ids=["A000", "A040"])
        self.assertEqual([row["id"] for row in selected["items"]], ["A000", "A040"])

    def test_ambiguous_mock_and_stale_evidence_fail_closed(self):
        rows = agent_items(self.pool, self.evidence + [self.evidence[0]], [])
        self.assertIsNone(rows[0]["candidate_evidence"])
        self.assertEqual(rows[0]["metrics"], {})
        filtered = alpha_page(rows, filters={"q": "A000", "minSharpe": "0"})
        self.assertEqual(filtered["total"], 0)
        rows = agent_items(self.pool, [{**self.evidence[0], "evidence_origin": "OFFLINE_DOMAIN_MOCK"},
                                       {**self.evidence[1], "policy_sha256": "c" * 64}], [])
        self.assertTrue(all(row["candidate_evidence"] is None for row in rows))
        self.assertEqual(agent_items({"status": "unavailable"}, self.evidence, []), [])

    def test_latest_failure_is_not_replaced_with_older_success(self):
        newer = {**self.entries[0], "candidate_status": "RA_FAILED", "latest_updated_at": "2026-12-16"}
        pool = merge_pool_entries({"entries": [self.entries[0], newer]})
        self.assertEqual(pool["candidate_count"], 0)
        self.assertEqual(pool["entries"], [newer])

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
