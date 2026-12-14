import unittest

from alpha_research.workflows.regular.field_pipeline.funnel import project_research_funnel


class ResearchFunnelTest(unittest.TestCase):
    def test_analyst10_shape_distinguishes_selection_from_failed_construction(self):
        # Synthetic fixture matching the historical funnel counts, not live evidence.
        fields = [f"field_{i}" for i in range(100)]
        structure = {"relationships": [{"anchor_field": f, "id": f} for f in fields[:7]],
                     "unresolved": ["dataset-wide reason, not field attribution"]}
        plan = {"target_field_ids": fields, "generation_complete": True,
                "field_skips": [{"field_id": f} for f in fields[7:]],
                "field_failures": [
                    {"field_id": f, "reason": "signal hypothesis requires its complete planned variant family",
                     "unresolved_reason": "no viable construction"} for f in fields[:5]
                ] + [{"field_id": f, "reason": "signal fields or operators rejected: []"}
                     for f in fields[5:7]]}
        report = project_research_funnel(plan, structure, {}, published_count=0)
        self.assertEqual(report["selected_anchors"], 7)
        self.assertEqual(report["unselected_anchors"], 93)
        self.assertEqual(report["failure_counts"], {"model_reported_unresolved": 5, "static_rejected": 2})
        self.assertEqual(report["admitted_expressions"], 0)
        self.assertFalse(report["economic_effectiveness_proven"])

    def test_partial_cursor_and_review_rejection(self):
        structure = {"relationships": [{"anchor_field": f, "id": f} for f in ["a", "b", "c"]],
                     "unresolved": []}
        plan = {"target_field_ids": ["a", "b", "c", "d"],
                "variants": [{"field_id": "a"}] * 3,
                "field_failures": [{"field_id": "b", "review_verdict": "REJECT"}],
                "groups": [{"size": 3}]}
        report = project_research_funnel(plan, structure, {"pending_groups": [{}]}, published_count=3)
        self.assertEqual(report["admitted_families"], 1)
        self.assertEqual(report["published_expressions"], 3)
        self.assertEqual(report["pending_selected_families"], 1)
        self.assertEqual(report["fields"][3]["state"], "unselected_pending")
        self.assertEqual(report["failure_counts"], {"economic_review_rejected": 1})
        self.assertFalse(report["generation_complete"])

    def test_no_signal_is_not_generation_failure(self):
        report = project_research_funnel(
            {"target_field_ids": ["a"], "field_skips": [{"field_id": "a"}],
             "generation_complete": True}, {"relationships": [], "unresolved": ["unknown"]},
            {}, published_count=0)
        self.assertEqual(report["rejected_families"], 0)
        self.assertEqual(report["fields"][0]["state"], "no_selected_hypothesis")
        self.assertEqual(report["structure_unresolved"], ["unknown"])
