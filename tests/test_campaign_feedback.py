"""Regression tests for bounded, scope-matched historical campaign feedback."""
import json
import tempfile
import unittest
from pathlib import Path

from alpha_research.workflows.regular.campaign_report import prior_campaign_findings, current_campaign_findings, write_campaign_summary
from alpha_research.workflows.regular.campaign.funnel_report import COUNTS, campaign_attempts


class CampaignFeedbackTests(unittest.TestCase):
    def test_feedback_is_scope_matched_bounded_and_summary_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            combinations = []
            for index in range(5):
                combinations.append({
                    "dataset_id": "analyst10", "region": "USA",
                    "delay": 1, "universe": "TOP3000",
                    "status": "completed", "alpha_count": 1,
                    "gate_counts": {"BLOCKED": 1},
                    "common_failures": {"LOW_SHARPE": 1},
                    "best_sharpe": {"alpha_id": f"A{index}", "sharpe": 0.2},
                    "attribution_status": "complete",
                    "attribution": ["historical result " + ("x" * 500)],
                })
            combinations.append({
                **combinations[0], "dataset_id": "other_dataset",
                "best_sharpe": {"alpha_id": "OUTSIDE", "sharpe": 9.9},
            })
            (root / "prior_summary.json").write_text(json.dumps({
                "campaign_id": "prior", "objective": "improve quality",
                "updated_at": "2026-11-20T00:00:00Z",
                "combinations": combinations,
            }), encoding="utf-8")
            items = [{
                "dataset_id": "analyst10", "region": "USA",
                "delay": 1, "universe": "TOP3000",
            }]
            feedback = prior_campaign_findings(root, "current", items)
            rows = feedback[("analyst10", "USA", 1, "TOP3000")]
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(row["campaign_id"] == "prior" for row in rows))
            self.assertTrue(all(len(text) <= 350 for row in rows
                                for text in row["attribution"]))
            self.assertNotIn("expression", rows[0])
            self.assertNotIn("OUTSIDE", json.dumps(rows))
            self.assertEqual(rows[0]["common_failures"], {"LOW_SHARPE": 1})


    def test_confirmed_anchors_are_scope_bound_and_summary_counts_each_observation(self):
        from alpha_research.workflows.regular.campaign.funnel_report import dataset_funnels
        with tempfile.TemporaryDirectory() as directory:
            batch = Path(directory)
            item = {"dataset_id": "ds", "region": "USA", "delay": 1, "universe": "U"}
            funnel = {**dict.fromkeys(COUNTS, 0), "schema_version": 1, "advisory_only": True,
                      "economic_effectiveness_proven": False, "generation_complete": True,
                      "target_fields": 2, "selected_anchors": 1, "unselected_anchors": 1,
                      "admitted_families": 1, "admitted_expressions": 1, "published_expressions": 1,
                      "failure_counts": {}, "fields": [{"field_id": "f1", "hypothesis_id": "h1"},
                                                       {"field_id": "f2", "hypothesis_id": None}]}
            result = {"dataset_id": "ds", "scope": item, "research_funnel": funnel}
            (batch / "results.json").write_text(json.dumps(result), encoding="utf-8")
            state = {"items": [item], "completed": [{"item_index": 0, "batch_dir": str(batch)}]}
            findings = current_campaign_findings(state, item)
            self.assertEqual(findings[0]["previous_anchor_fields"], ["f1"])
            self.assertEqual(current_campaign_findings(state, dict(item, universe="U2")), [])
            totals = dataset_funnels([*findings, *findings, {"dataset_id": "ds"}])
            self.assertEqual(len(totals), 1)
            self.assertEqual(totals[0]["target_fields"], 4)
            self.assertEqual(totals[0]["published_expressions"], 2)
            self.assertEqual(totals[0]["unselected_anchors"], 2)

    def test_repeated_attempts_and_failed_generation_are_visible_without_causal_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = {"dataset_id": "analyst10", "region": "USA", "delay": 1, "universe": "TOP3000"}
            funnel = {**{key: 0 for key in COUNTS}, "schema_version": 1,
                      "advisory_only": True, "economic_effectiveness_proven": False,
                      "generation_complete": True, "target_fields": 2,
                      "selected_anchors": 1, "unselected_anchors": 1,
                      "processed_unselected_fields": 1, "rejected_families": 1,
                      "failure_counts": {"static_rejected": 1}}
            for name in ("first", "second", "wrong_scope"):
                batch = root / name
                batch.mkdir()
                result = {"dataset_id": item["dataset_id"], "scope": {**item},
                          "research_funnel": funnel, "generation_failure_code": "GENERATION_REJECTED"}
                if name == "wrong_scope":
                    result["scope"]["universe"] = "TOP1000"
                (batch / "results.json").write_text(json.dumps(result), encoding="utf-8")
            state = {"campaign_id": "current", "request": {"objective": "research"}, "status": "unresolved",
                     "updated_at": "2026-12-15", "items": [item], "completed": [],
                     "failures": [{"item_index": 0, "attempt": n, "batch_ref": str(root / name),
                                   "recorded_at": f"2026-12-15T00:00:0{n}", "reason": "failed"}
                                  for n, name in enumerate(("first", "second", "wrong_scope"), 1)]}
            attempts, totals = campaign_attempts(state)
            self.assertEqual(len(attempts), 3)
            self.assertEqual(totals["observed_attempt_count"], 2)
            self.assertEqual(totals["counts"]["target_fields"], 4)
            self.assertEqual(totals["failure_counts"], {"static_rejected": 2})
            self.assertIsNone(attempts[-1]["research_funnel"])
            feedback = current_campaign_findings(state, item)
            self.assertEqual([row["status"] for row in feedback], ["generation_rejected"] * 2)
            self.assertTrue(all(row["economic_effectiveness_proven"] is False for row in feedback))
            report = write_campaign_summary(state, root / "current_summary.json")
            self.assertEqual(len(report["research_attempts"]), 3)
            self.assertEqual(report["research_funnel_totals"], totals)


if __name__ == "__main__":
    unittest.main()
