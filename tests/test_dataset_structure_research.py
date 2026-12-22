"""Relationship validation and comparison use the exact recorded expression and scope."""

import unittest

from alpha_research.expressions.validator import validate


def relationship():
    return {
        "id": "relative_signal",
        "anchor_field": "a",
        "field_ids": ["a", "b"],
        "mechanism": "Relative valuation of comparable observations",
        "unit_alignment": "Both fields measure the same quantity in the same units",
        "time_alignment": "Both refer to the same observation horizon",
        "normalization": "Rank each leg before measuring the relative position",
        "denominator_risk": "No division is used",
        "expected_behavior": "Persistent relative deviations may predict reversal",
        "failure_criterion": "No improvement over the single-field reference",
        "control_question": "Does smoothing the relative signal reduce turnover?",
    }


class RelationshipAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.expression = "rank(a)-rank(b)"
        self.catalog = {f: {"type": "MATRIX", "dataset": "data"} for f in ("a", "b", "c")}
        self.evidence = {**relationship(), "expression": self.expression, "dataset_id": "data"}

    def check(self, expression=None, evidence=None):
        return validate(
            expression or self.expression,
            "data",
            self.catalog,
            {"rank", "ts_mean"},
            relationship_evidence=evidence,
        )

    def test_processed_difference_requires_exact_evidence(self):
        self.assertEqual(self.check()["verdict"], "REJECT")
        self.assertEqual(self.check(evidence=self.evidence)["verdict"], "PASS")
        self.assertEqual(self.check("rank(a)-rank(c)", self.evidence)["verdict"], "REJECT")

    def test_missing_alignment_and_wrong_dataset_are_rejected(self):
        for change in (
            {"time_alignment": ""},
            {"dataset_id": "other"},
            {"field_ids": ["a"]},
            {"normalization": None},
            {"denominator_risk": ""},
        ):
            with self.subTest(change=change):
                self.assertEqual(self.check(evidence={**self.evidence, **change})["verdict"], "REJECT")

    def test_relationship_does_not_enable_splicing_or_constant_arithmetic(self):
        for expr in ("rank(a)+rank(b)", "rank(a)*rank(b)", "rank(a/b)-1"):
            with self.subTest(expr=expr):
                self.assertEqual(
                    self.check(expr, {**self.evidence, "expression": expr})["verdict"], "REJECT"
                )


class StructureComparisonTests(unittest.TestCase):
    def test_missing_control_and_holdout_are_not_reported_as_success(self):
        from alpha_research.workflows.regular.structure_comparison import compare_structures

        variants = [
            {
                "expression": "rank(a)",
                "comparison": {
                    "relationship_id": "relative",
                    "stage": "baseline",
                    "parent_expression": None,
                },
            },
            {
                "expression": "rank(a)-rank(b)",
                "comparison": {
                    "relationship_id": "relative",
                    "stage": "mechanism",
                    "parent_expression": "rank(a)",
                },
            },
            {
                "expression": "rank(ts_mean(a-b,5))",
                "comparison": {
                    "relationship_id": "relative",
                    "stage": "control",
                    "parent_expression": "rank(a)-rank(b)",
                },
            },
        ]
        observed = {
            "rank(a)": {"metrics": {"sharpe": 1.0, "turnover": 0.2}},
            "rank(a)-rank(b)": {"metrics": {"sharpe": 1.2, "turnover": 0.3}},
        }
        report = compare_structures(variants, observed)
        self.assertEqual(report["comparisons"][0]["status"], "measured")
        self.assertAlmostEqual(report["comparisons"][0]["metric_deltas"]["sharpe"], 0.2)
        self.assertEqual(report["comparisons"][1]["status"], "pending")
        self.assertEqual(report["out_of_sample"], "unverified")
        self.assertFalse(report["effectiveness_proven"])

    def test_nonfinite_metrics_remain_missing(self):
        from alpha_research.workflows.regular.structure_comparison import compare_structures

        variants = [
            {
                "expression": "new",
                "comparison": {
                    "relationship_id": "relative",
                    "stage": "mechanism",
                    "parent_expression": "old",
                },
            }
        ]
        report = compare_structures(
            variants, {"new": {"metrics": {"sharpe": float("nan")}}, "old": {"metrics": {"sharpe": 1.0}}}
        )
        self.assertEqual(report["comparisons"][0]["metric_deltas"], {})
        self.assertEqual(report["comparisons"][0]["status"], "pending")
