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

    def test_mechanism_identity_uses_source_scope_and_exact_economic_declaration(self):
        original = mechanism_key(self.hypothesis, "dataset", "source")
        self.assertEqual(original, mechanism_key({**self.hypothesis, "field_ids": ["b", "a"]},
                                                 "dataset", "source"))
        self.assertNotEqual(original, mechanism_key(self.hypothesis, "dataset", "changed"))
        self.assertNotEqual(original, mechanism_key({**self.hypothesis, "expected_sign": "negative"},
                                                    "dataset", "source"))


if __name__ == "__main__":
    unittest.main()
