"""Offline admission checks for the versioned signal research contract."""
import unittest

from alpha_research.expressions.relationships import RELATIONSHIP_TEXT
from alpha_research.expressions.validator import validate


class SignalHypothesisContractTests(unittest.TestCase):
    def setUp(self):
        self.catalog = {field: {"dataset": "data", "type": "MATRIX"} for field in ("a", "b")}
        self.operators = {"rank", "ts_mean", "trade_when", "multiply"}
        self.declaration = {
            "contract": "signal_hypothesis_v1", "stage": "signal", "dataset_id": "data",
            "hypothesis_id": "revision", "field_ids": ["a", "b"], "anchor_field": "a",
            "design": "standalone", "expected_sign": "positive",
            "prediction_horizon": "next 20 trading days",
            "evidence_basis": "Both fields measure comparable forecast revisions.",
            "component_rationale": "Combine the magnitude and sign of revisions.",
            **{key: "Test under the stated forecast-revision mechanism." for key in RELATIONSHIP_TEXT},
        }

    def test_justified_arithmetic_requires_exact_signal_declaration(self):
        expr = "rank(a)*rank(b)"
        self.assertEqual(validate(expr, "data", self.catalog, self.operators)["verdict"], "REJECT")
        evidence = dict(self.declaration, expression=expr)
        self.assertEqual(validate(expr, "data", self.catalog, self.operators,
                                  relationship_evidence=evidence)["verdict"], "PASS")
        self.assertEqual(validate("rank(b)*rank(a)", "data", self.catalog, self.operators,
                                  relationship_evidence=evidence)["verdict"], "REJECT")

    def test_missing_value_literal_does_not_invalidate_exact_field_binding(self):
        operators = self.operators | {"if_else", "sign", "is_nan"}
        for literal in ("nan", "NaN"):
            expression = f"rank(if_else(is_nan(b), {literal}, multiply(a, sign(b))))"
            evidence = dict(self.declaration, expression=expression)
            verdict = validate(expression, "data", self.catalog, operators, relationship_evidence=evidence)
            self.assertEqual(verdict["fields"], ["a", "b"])
            self.assertEqual(verdict["verdict"], "PASS")
        self.assertEqual(validate("rank(unknown_field)", "data", self.catalog, operators)["verdict"], "REJECT")

if __name__ == "__main__":
    unittest.main()
