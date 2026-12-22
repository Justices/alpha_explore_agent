"""Pure preregistered mechanism lifecycle and feedback tests."""
import unittest

from alpha_research.knowledge.mechanisms import (
    valid_evaluation_rule, experiment_outcome, mechanism_key,
)


def observation(stage, values):
    return {"stage": stage, "annual": {"status": "observed", "years": [
        {"year": 2020 + i, "sharpe": value} for i, value in enumerate(values)]}}


class MechanismMemoryTests(unittest.TestCase):
    def setUp(self):
        self.rule = {"metric": "sharpe", "basis": "delta_vs_baseline",
                     "direction": "higher", "support_threshold": 0.2,
                     "falsify_threshold": -0.2, "min_years": 2}
        self.hypothesis = {"design": "comparison", "evaluation_rule": self.rule,
            "field_ids": ["a", "b"], "mechanism": "Forecast revision",
            "prediction_horizon": "20 days", "expected_sign": "positive",
            "graph_edge_ids": ["rel-one"]}

    def test_rule_is_explicit_ordered_and_never_one_year(self):
        self.assertTrue(valid_evaluation_rule(None, "standalone"))
        self.assertTrue(valid_evaluation_rule(self.rule, "comparison"))
        self.assertFalse(valid_evaluation_rule(self.rule, "standalone"))
        self.assertFalse(valid_evaluation_rule({**self.rule, "min_years": 1}, "comparison"))
        self.assertFalse(valid_evaluation_rule({**self.rule, "support_threshold": -1}, "comparison"))

    def test_sibling_outcomes_do_not_mix_evidence_or_fill_a_missing_readback(self):
        from tests.postgresql_instance import checkpoint_evidence
        from alpha_research.workflows.regular.mechanism_memory import (
            measured_experiments, project_incremental_experiments,
        )
        hypothesis = {**self.hypothesis, "design": "standalone", "anchor_field": "a",
                      "mechanism_key": "k", "id": "h", "failure_criterion": "test",
                      "evaluation_rule": {**self.rule, "basis": "absolute"}}
        expressions = ["rank(a-b)", "rank(ts_mean(a-b,5))", "rank(ts_delta(a-b,5))"]
        plan = {"variants": [{"expression": expr, "comparison": {"relationship_id": "h"}}
                             for expr in expressions]}
        rows = [{**observation("signal", [n, n]), "alpha_id": str(n), "expression": expr,
                 "mechanism_key": "k", "hypothesis_id": "h", "metrics": {}, "gate_status": "PENDING",
                 "gate_failures": [], "source_ref": "fixture", "results_sha256": "r", "receipt_sha256": "s"}
                for expr, n in zip(expressions, [1, -1])]
        saved = checkpoint_evidence(plan=plan, observations=list(reversed(rows)), hypothesis=hypothesis)
        experiments = list(measured_experiments("fixture", "batch", saved["hypothesis"],
                                                saved["plan"]["variants"], saved["observations"]))
        feedback = project_incremental_experiments({"source_sha256": "fixture", "experiments": experiments})
        self.assertEqual([e["status"] for e in experiments], ["SUPPORTED", "FALSIFIED", "PROPOSED"])
        self.assertEqual([e["expression"] for e in experiments], expressions)
        self.assertEqual(len({e["experiment_id"] for e in experiments}), 3)
        self.assertEqual([e["experiment_id"] for e in feedback],
                         [e["experiment_id"] for e in experiments[:2]])

    def test_lifecycle_requires_full_family_and_aligned_annual_rule(self):
        base = observation("baseline", [1, 1])
        control = observation("control", [1, 1])
        self.assertEqual(experiment_outcome(self.hypothesis, [])["status"], "PROPOSED")
        self.assertEqual(experiment_outcome(self.hypothesis, [base])["status"], "TESTED")
        for values, expected in (([1.5, 1.4], "SUPPORTED"), ([0.5, 0.6], "FALSIFIED"),
                                 ([1.5, 0.6], "INCONCLUSIVE"), ([0.1], "INCONCLUSIVE")):
            with self.subTest(values=values):
                outcome = experiment_outcome(self.hypothesis, [base, observation("mechanism", values), control])
                self.assertEqual(outcome["status"], expected)
        no_rule = {**self.hypothesis, "evaluation_rule": None}
        self.assertEqual(experiment_outcome(no_rule, [base, observation("mechanism", [0.1, 0.1]),
                                                     control])["status"], "INCONCLUSIVE")

    def test_technical_missing_observation_and_partial_years_not_falsification(self):
        bad = observation("mechanism", [0.0, 0.0])
        bad["annual"]["status"] = "partial"
        self.assertEqual(experiment_outcome(self.hypothesis, [observation("baseline", [1, 1]),
            bad, observation("control", [1, 1])])["status"], "INCONCLUSIVE")

    def test_incremental_projection_keeps_verified_experiment_limit_and_scope(self):
        from alpha_research.workflows.regular.mechanism_memory import project_incremental_experiments

        observation = {"expression": "rank(a)", "alpha_id": "x", "stage": "signal",
                       "metrics": {}, "gate_status": "PENDING", "gate_failures": [],
                       "source_ref": "results.json", "results_sha256": "r", "receipt_sha256": "s"}
        template = {"mechanism_key": "m", "hypothesis_id": "h", "field_ids": ["a"],
                    "evaluation_rule": None, "status": "INCONCLUSIVE", "reason": "no_rule",
                    "measurements": [], "conclusion_scope": "preregistered_experiment_only",
                    "general_effectiveness_proven": False, "out_of_sample": "unverified"}
        experiments = [{**template, "experiment_id": str(i), "observations": [observation]}
                       for i in range(8)]
        experiments.append({**template, "experiment_id": "missing", "observations": []})
        rows = project_incremental_experiments({"experiments": experiments, "source_sha256": "original"})
        self.assertEqual([row["experiment_id"] for row in rows], ["2", "3", "4", "5", "6", "7"])
        self.assertTrue(all(row["out_of_sample"] == "unverified" for row in rows))
        self.assertTrue(all(row["observations"][0]["receipt_sha256"] == "s" for row in rows))

    def test_mechanism_identity_uses_source_scope_and_exact_economic_declaration(self):
        original = mechanism_key(self.hypothesis, "dataset", "source")
        self.assertEqual(original, mechanism_key({**self.hypothesis, "field_ids": ["b", "a"]},
                                                 "dataset", "source"))
        self.assertNotEqual(original, mechanism_key(self.hypothesis, "dataset", "changed"))
        self.assertNotEqual(original, mechanism_key({**self.hypothesis, "expected_sign": "negative"},
                                                    "dataset", "source"))


if __name__ == "__main__":
    unittest.main()
