"""Offline readback feedback only uses matched, settled observations."""
import json
import unittest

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
