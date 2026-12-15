"""Offline readback feedback only uses matched, settled observations."""
import unittest
from copy import deepcopy

from alpha_research.workflows.regular.field_pipeline.feedback import observed_signal_rows, qualified_feedback_rows


class SignalFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.intent = {
            "status": "READ_BACK", "alpha_ids": ["A1"],
            "settings": {"region": "USA", "delay": 1, "test_period": "P1Y0M0D"},
            "request": {"variants": [{"expression": "rank(a)", "research": {
                "relationship_evidence": {"contract": "signal_hypothesis_v1",
                                           "hypothesis_id": "revision", "stage": "signal"}}}]},
        }
        self.raw = {"alpha_results": [{"alpha_id": "A1", "expression": "rank(a)",
            "success": True, "details": {"id": "A1", "regular": {"code": "rank(a)"},
            "settings": {"region": "USA", "delay": 1, "testPeriod": "P1Y0M0D"},
            "is": {"sharpe": 0.8, "fitness": 0.5, "turnover": 0.2, "margin": float("nan")}}}]}

    def test_matched_readback_is_advisory_and_finite(self):
        rows = observed_signal_rows(self.intent, self.raw, "receipt.json")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["metrics"], {"sharpe": 0.8, "fitness": 0.5, "turnover": 0.2})
        self.assertEqual(rows[0]["qualification"], "not_evaluated")
        self.assertFalse(rows[0]["causal_effect_proven"])

    def test_qualification_snapshot_is_advisory_and_bound_to_saved_gate(self):
        rows = observed_signal_rows(self.intent, self.raw, "receipt.json")
        qualified = qualified_feedback_rows(rows, {"A1": {
            "status": "RA_FAILED", "ra_fail_count": 1, "failures": ["LOW_SHARPE"], "pending": [],
        }}, "gate.json", "a" * 64)
        self.assertEqual(qualified[0]["qualification_status_at_record"], "RA_FAILED")
        self.assertEqual(qualified[0]["qualification_evidence_sha256"], "a" * 64)
        self.assertEqual(qualified[0]["qualification_failures"], ["LOW_SHARPE"])
        self.assertFalse(qualified[0]["causal_effect_proven"])
        self.assertEqual(rows[0]["qualification"], "not_evaluated")
        self.assertEqual(qualified_feedback_rows(rows, {}, "gate.json", "a" * 64), rows)

    def test_unknown_post_or_wrong_expression_or_settings_not_feedback(self):
        self.assertEqual(observed_signal_rows({**self.intent, "status": "POSTING"},
                                              self.raw, "receipt.json"), [])
        for key, value in (("regular", {"code": "rank(b)"}), ("settings", {"region": "CHN"})):
            raw = deepcopy(self.raw)
            raw["alpha_results"][0]["details"][key] = value
            self.assertEqual(observed_signal_rows(self.intent, raw, "receipt.json"), [])


if __name__ == "__main__":
    unittest.main()
