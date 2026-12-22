"""Optional feedback staging never turns an experiment into a field fact."""
import unittest
from unittest.mock import Mock

from alpha_research.state.fingerprint import fingerprint_json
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
        journal = Mock()
        store = FeedbackProposalStore(journal, "batch-1")
        first = [store.retain(x) for x in values]
        self.assertEqual(first, [store.retain(x) for x in values])
        self.assertEqual(first, [fingerprint_json(x) for x in values])
        self.assertEqual(len(set(first)), 2)
        journal.feedback.return_value = [{"proposal": x, "sha256": digest}
                                         for x, digest in zip(values, first, strict=True)]
        self.assertEqual(len(store.list()["items"]), 2)
        journal.feedback.assert_called_once_with("batch-1", None, 51)
        journal.feedback.return_value[0]["proposal"] = {}
        with self.assertRaisesRegex(ValueError, "feedback evidence changed"):
            store.list()
