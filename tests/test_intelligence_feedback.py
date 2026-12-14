"""Optional feedback staging never turns an experiment into a field fact."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from alpha_research.knowledge.research_feedback import proposals, FeedbackProposalStore


class IntelligenceFeedbackTests(unittest.TestCase):
    def test_two_advisory_proposals_are_idempotent(self):
        rows = [{"alpha_id": "A1", "expression": "rank(a)", "hypothesis_id": "h",
                 "metrics": {"sharpe": 0.1}, "qualification": "not_evaluated"}]
        variants = [{"expression": "rank(a)", "research": {"relationship_evidence": {"field_ids": ["a"]}}}]
        values = proposals(account_namespace="a" * 64, dataset_id="d1",
                           scope={"region": "USA", "delay": 1, "universe": "TOP3000"},
                           research_id="research:1",
                           source={"receipt_sha256": "b" * 64, "request_sha256": "c" * 64},
                           observations=rows, variants=variants)
        self.assertEqual({x["kind"] for x in values}, {"data_feedback", "research_feedback"})
        self.assertTrue(all(x["status"] == "PENDING_REVIEW" and not x["qualification_authority"] for x in values))
        with TemporaryDirectory() as directory:
            store = FeedbackProposalStore(directory)
            first = [store.retain(x) for x in values]
            self.assertEqual(first, [store.retain(x) for x in values])
            self.assertEqual(len(list(Path(directory).rglob("*.json"))), 2)
            path = store.root / (first[0] + ".json")
            path.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                store.retain(values[0])
