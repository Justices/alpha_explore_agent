"""Relationship checks use the exact recorded expression and scope."""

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
