"""Offline admission checks for the versioned signal research contract."""
import unittest
from types import SimpleNamespace

from alpha_research.expressions.relationships import RELATIONSHIP_TEXT
from alpha_research.expressions.validator import validate
from alpha_research.workflows.regular.errors import BatchRecoveryRequired, ResearchError
from alpha_research.workflows.regular.signal_research import (
    skipped_field,
    validate_signal_progress,
)
from alpha_research.workflows.regular.structure_research import (
    prepare_variants,
    validate_plan,
)


def hypothesis(*, fields=("a",), design="standalone"):
    return {
        "id": "revision", "anchor_field": "a", "field_ids": list(fields),
        "design": design, "expected_sign": "positive",
        "prediction_horizon": "next 20 trading days",
        "evidence_basis": "Captured descriptions identify comparable forecast revisions.",
        **{key: "Test under the stated forecast-revision mechanism." for key in RELATIONSHIP_TEXT},
    }


def variant(expr):
    return {"expression": expr, "reason": "Test the incremental information.",
            "research": {key: "Specific forecast revision hypothesis." for key in (
                "idea", "data_rationale", "operator_rationale", "field_relationship",
                "settings_rationale", "expected_behavior", "failure_criterion")}}


class SignalHypothesisContractTests(unittest.TestCase):
    def setUp(self):
        self.catalog = {field: {"dataset": "data", "type": "MATRIX"} for field in ("a", "b")}
        self.operators = {"rank", "ts_mean", "trade_when", "multiply"}
        self.context = SimpleNamespace(field_research_version=3, dataset_id="data",
                                       research_type="REGULAR", operator_catalog=None,
                                       fields=[{"id": "a"}, {"id": "b"}])

    def test_single_field_predictive_hypothesis_does_not_need_complexity(self):
        plan = validate_plan({"relationships": [hypothesis()], "unresolved": []},
                             self.catalog, version=3)
        result = prepare_variants([variant("rank(a)")], "a", plan, self.context,
                                  self.catalog, self.operators, set())
        self.assertEqual(result[0]["comparison"]["stage"], "signal")
        self.assertEqual(result[0]["research"]["relationship_evidence"]["field_ids"], ["a"])

    def alternatives(self, *expressions):
        plan = {"relationships": [hypothesis()], "standalone_policy": "structural_variants_v1",
                "signal_review_contract": "signal_economic_review_v1"}
        return prepare_variants([variant(expr) for expr in expressions], "a", plan, self.context,
                                self.catalog, self.operators | {"reverse", "ts_delta", "ts_rank"}, set())

    def test_structurally_distinct_standalones_share_a_hypothesis_without_parent_deltas(self):
        items = self.alternatives("rank(a)", "rank(ts_mean(a,5))", "ts_rank(ts_delta(a,5),20)")
        self.assertEqual(len({v["comparison"]["structure_fingerprint"] for v in items}), 3)
        for i, item in enumerate(items, 1):
            info = item["comparison"]
            self.assertEqual((info["relationship_id"], info["stage"]), ("revision", "signal"))
            self.assertIsNone(info["parent_expression"])
            self.assertEqual((info["signal_index"], info["signal_count"]), (i, 3))
            evidence = item["research"]["relationship_evidence"]
            self.assertEqual(evidence["expression"], item["expression"])
            self.assertEqual(evidence["hypothesis_id"], "revision")

    def test_parameters_aliases_and_direction_are_not_new_structures(self):
        for first, second in (
            ("rank(ts_mean(a,5))", "rank(ts_mean(a,60))"),
            ("rank(a)", "reverse(rank(a))"),
            ("rank(a)", "-rank(a)"),
            ("rank(a)", "rank(rank(a))"),
            ("rank(a)", "rank(a,rate=3)"),
            ("rank(a)", "multiply(rank(a),2)"),
            ("rank(a)", "rank(a) * -1"),
            ("rank(a)", "rank(a+3)"),
        ):
            with self.subTest(second=second), self.assertRaisesRegex(ResearchError, "change structure"):
                self.alternatives(first, second)

    def test_standalone_bounds_and_original_field_binding(self):
        six = self.alternatives("rank(a)", "rank(ts_mean(a,5))", "rank(ts_delta(a,5))",
                                "ts_rank(a,5)", "rank(ts_delta(ts_mean(a,5),10))",
                                "rank(ts_mean(ts_delta(a,5),10))")
        self.assertEqual([v["comparison"]["signal_index"] for v in six], list(range(1, 7)))
        with self.assertRaises(ResearchError):
            self.alternatives()
        with self.assertRaisesRegex(ResearchError, "complete planned"):
            self.alternatives(*["rank(a)"] * 7)
        with self.assertRaisesRegex(ResearchError, "fields or operators"):
            self.alternatives("rank(a)", "ts_rank(b,20)")
        for plan in ({"relationships": [hypothesis()]},
                     {"relationships": [hypothesis()], "standalone_policy": "structural_variants_v1"}):
            with self.assertRaises(ResearchError):
                prepare_variants([variant("rank(a)"), variant("rank(ts_mean(a,5))")],
                                 "a", plan, self.context, self.catalog, self.operators, set())

    def test_justified_arithmetic_requires_exact_signal_declaration(self):
        plan = validate_plan({"relationships": [hypothesis(fields=("a", "b"))], "unresolved": []},
                             self.catalog, version=3)
        expr = "rank(a)*rank(b)"
        self.assertEqual(validate(expr, "data", self.catalog, self.operators)["verdict"], "REJECT")
        accepted = prepare_variants([variant(expr)], "a", plan, self.context,
                                    self.catalog, self.operators, set())
        evidence = accepted[0]["research"]["relationship_evidence"]
        self.assertEqual(validate(expr, "data", self.catalog, self.operators,
                                  relationship_evidence=evidence)["verdict"], "PASS")
        self.assertEqual(validate("rank(b)*rank(a)", "data", self.catalog, self.operators,
                                  relationship_evidence=evidence)["verdict"], "REJECT")

    def test_missing_value_literal_does_not_invalidate_exact_field_binding(self):
        plan = validate_plan({"relationships": [hypothesis(fields=("a", "b"))], "unresolved": []},
                             self.catalog, version=3)
        operators = self.operators | {"if_else", "sign", "is_nan"}
        for literal in ("nan", "NaN"):
            expression = f"rank(if_else(is_nan(b), {literal}, multiply(a, sign(b))))"
            item = prepare_variants([variant(expression)], "a", plan, self.context,
                                    self.catalog, operators, set())[0]
            evidence = item["research"]["relationship_evidence"]
            verdict = validate(expression, "data", self.catalog, operators, relationship_evidence=evidence)
            self.assertEqual(verdict["fields"], ["a", "b"])
            self.assertEqual(verdict["verdict"], "PASS")
        self.assertEqual(validate("rank(unknown_field)", "data", self.catalog, operators)["verdict"], "REJECT")

    def test_no_hypothesis_no_production_and_no_incomplete_family(self):
        empty = {"relationships": [], "unresolved": ["No predictive mechanism is supported."]}
        with self.assertRaises(ResearchError):
            prepare_variants([variant("rank(b)")], "b", empty, self.context,
                             self.catalog, self.operators, set())
        plan = {"relationships": [hypothesis(design="comparison")], "unresolved": []}
        with self.assertRaises(ResearchError):
            prepare_variants([variant("rank(a)")], "a", plan, self.context,
                             self.catalog, self.operators, set())

    def test_ppa_hypotheses_and_variants_keep_profile_limits(self):
        self.context.research_type = "PPA"
        plan = {"relationships": [hypothesis(fields=("a", "b", "c", "d"))], "unresolved": []}
        with self.assertRaises(ResearchError):
            validate_plan(plan, {"a", "b", "c", "d"}, version=3, ppa=True)
        single = {"relationships": [hypothesis()], "unresolved": []}
        for count in (8, 9):
            expression = "rank(" * count + "a" + ")" * count
            if count == 8:
                self.assertEqual(len(prepare_variants([variant(expression)], "a", single,
                    self.context, self.catalog, self.operators, set())), 1)
            else:
                with self.assertRaises(ResearchError):
                    prepare_variants([variant(expression)], "a", single,
                                     self.context, self.catalog, self.operators, set())

    def test_direction_and_horizon_are_required_and_skips_are_verified(self):
        plan = {"relationships": [hypothesis()], "unresolved": []}
        with self.assertRaises(ResearchError):
            validate_plan({"relationships": [{**hypothesis(), "expected_sign": ""}], "unresolved": []},
                          self.catalog, version=3)
        saved = {"target_field_ids": ["a", "b"], "generation_complete": True,
                 "generation_progress": {"next_field_offset": 2, "packet_size": 4},
                 "variants": [{"field_id": "a"}], "field_failures": [],
                 "field_skips": [skipped_field("b")]}
        validate_signal_progress(self.context, saved, plan)
        saved["field_skips"] = []
        with self.assertRaises(BatchRecoveryRequired):
            validate_signal_progress(self.context, saved, plan)


if __name__ == "__main__":
    unittest.main()
