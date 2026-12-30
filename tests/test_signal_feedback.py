"""Offline readback feedback only uses matched, settled observations."""
import json
import unittest
from copy import deepcopy

from alpha_research.workflows.regular.field_pipeline.feedback import observed_signal_rows, qualified_feedback_rows
from alpha_research.workflows.regular.batch_feedback import (
    MAX_HISTORY_BYTES, MAX_HISTORY_ROWS, historical_rows, packet_feedback,
)


class BatchFeedbackTests(unittest.TestCase):
    def test_missing_evidence_and_unmatched_findings_cannot_become_refutations(self):
        row = dict(alpha_id="A", fields=["z"], metrics={"sharpe": .3}, unavailable_or_oversize=[],
                   checks={"reported": True, "exceptions": [], "omitted": 0})
        context = {"part": {"readback_id": "rb"}, "receipt_sha256": "r"}
        finding = {"alpha_id": "A", "classification": "refutation", "reason": "weak"}
        for changes, result in (
            ({"metrics": {"long_count": 3}}, [finding]),
            ({"checks": {"reported": True, "exceptions": [{"result": "PENDING"}], "omitted": 0}}, [finding]),
            ({"unavailable_or_oversize": ["failure_criterion"]}, [finding]),
            ({}, [dict(finding, alpha_id="another")]), ({}, [finding, finding]), ({}, []),
        ):
            with self.subTest(changes=changes, findings=result):
                given = {**row, **changes}
                observed, = historical_rows(dict(context, observations=[given]), ({"findings": result}, "call"))
                self.assertIsNone(observed["model_interpretation"])
                self.assertEqual(observed["metrics"], given["metrics"])
                projected = packet_feedback(dict(batch_id="b", observations=[observed], settings={}), ["z"], {})
                focus = "identify_evidence_gaps" if changes else "test_distinct_hypothesis"
                self.assertEqual(projected["observations"][0]["research_focus"], focus)

    def test_projection_respects_the_entire_field_set_row_limit_and_utf8_byte_limit(self):
        row = dict(fields=["z"], metrics={"sharpe": .3}, unavailable_or_oversize=[],
                   checks={"reported": True, "exceptions": [], "omitted": 0})
        history = dict(batch_id="b", settings={"decay": 2}, observations=[dict(row, fields=["z", "x"])])
        self.assertIsNone(packet_feedback(history, ["z"], {}))
        for text in ("small", "研究" * 850):
            history["observations"][1:] = [dict(row, hypothesis=text) for _ in range(12)]
            result = packet_feedback(history, ["z"], {"decay": 3})
            self.assertTrue(result["settings_changed"])
            self.assertEqual(result["omitted"] + len(result["observations"]), 12)
            self.assertTrue(all(item["fields"] == ["z"] for item in result["observations"]))
            self.assertLessEqual(len(json.dumps(result, ensure_ascii=False).encode("utf-8")), MAX_HISTORY_BYTES)
            count = len(result["observations"])
            self.assertGreater(count, 0)
            if text == "small":
                self.assertEqual(count, MAX_HISTORY_ROWS)
            else:
                self.assertLess(count, MAX_HISTORY_ROWS)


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
