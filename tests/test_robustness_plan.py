"""Perturbation planning must preserve operator semantics and finite budgets."""
import importlib.util
import unittest


class RobustnessPlanTests(unittest.TestCase):
    def plan(self, expression, budget, operators=None):
        self.assertIsNotNone(importlib.util.find_spec("alpha_research.expressions.robustness"))
        from alpha_research.expressions.robustness import WindowPerturbationPlanner
        return WindowPerturbationPlanner(max_additional_simulations=budget).plan(expression, operators or [
            {"name": "ts_mean", "definition": "ts_mean(x, d)", "scope": ["REGULAR"]},
            {"name": "signed_power", "definition": "signed_power(x, y)", "scope": ["REGULAR"]},
            {"name": "rank", "definition": "rank(x, rate=2)", "scope": ["REGULAR"]}])

    def test_only_live_window_arguments_are_perturbed(self):
        plan = self.plan("signed_power(rank(ts_mean(x, 20)), 1.5)", 2)
        self.assertEqual(plan["required_simulations"], 2)
        self.assertEqual({row["window"] for row in plan["variants"]}, {16, 24})
        self.assertTrue(all("1.5" in row["expression"] for row in plan["variants"]))
        self.assertFalse(plan["execution_authorized"])
        self.assertEqual(plan["reserved_simulations"], 0)

    def test_budget_keeps_complete_pairs_and_reports_unexamined_parameters(self):
        plan = self.plan("rank(ts_mean(ts_mean(x, 20), 60))", 3)
        self.assertEqual(plan["required_simulations"], 4)
        self.assertEqual(len(plan["variants"]), 2)
        self.assertEqual(plan["unexamined_parameter_count"], 1)
        self.assertEqual(self.plan("rank(ts_mean(x, 20))", 0)["status"], "budget_required")

    def test_unknown_signature_does_not_turn_an_arbitrary_number_into_a_window(self):
        plan = self.plan("rank(ts_mean(x, 20))", 2,
                         [{"name": "ts_mean", "definition": None, "scope": ["REGULAR"]}])
        self.assertEqual(plan["variants"], [])
        self.assertIn("ts_mean", plan["unresolved_operators"])

    def test_named_window_and_non_window_parameters(self):
        plan = self.plan("rank(ts_mean(x, d=20), rate=2)", 2)
        self.assertEqual(len(plan["variants"]), 2)
        self.assertTrue(all("rate=2" in row["expression"] for row in plan["variants"]))

    def test_negative_or_unbounded_budget_is_rejected(self):
        for budget in (-1, True, 1000000):
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                self.plan("rank(x)", budget)


if __name__ == "__main__":
    unittest.main()
