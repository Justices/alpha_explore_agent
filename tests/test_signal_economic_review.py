"""Independent pre-backtest economic review tests."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.signal_review import (
    component_inventory,
    review_families,
    verify_saved_review,
)


def variant(expression):
    return {"expression": expression, "field_id": "a", "reason": "Extract revision",
            "comparison": {"stage": "signal", "relationship_id": "revision"},
            "research": {"idea": "Forecast revision"}}


def answer(request, verdict="PASS"):
    return {"expression": request["expression"], "verdict": verdict,
            "reason": "Evaluate revision mechanism", "hypothesis_consistent": True,
            "material_risk_unresolved": False, "risks": [],
            "components": [{"component_id": row["component_id"], "operator": row["operator"],
                            "assessment": "informative", "contribution": "Extract or scale information"}
                           for row in request["components"]]}


class SignalEconomicReviewTests(unittest.TestCase):
    def setUp(self):
        self.context = SimpleNamespace(dataset_id="data", scope={"region": "USA"},
                                       research_type="REGULAR")
        self.decisions = Mock()

    def respond(self, request, mutation=None):
        rows = [answer(row) for row in request["variants"]]
        if mutation:
            mutation(rows)
        return SimpleNamespace(decision={"reviews": rows}, call_id="review-call",
                               identity=SimpleNamespace(session_id="review-session"))

    def test_operator_instances_and_saved_binding(self):
        expression = "rank(ts_mean(rank(a),20))"
        self.assertEqual([row["operator"] for row in component_inventory(expression)],
                         ["rank", "ts_mean", "rank"])
        original = variant(expression)
        family = {"a": [copy.deepcopy(original)]}
        self.decisions.decide.side_effect = lambda task, req, **kw: self.respond(req)
        passed, failed = review_families(self.decisions, None, self.context, family)
        self.assertFalse(failed)
        verified = copy.deepcopy(original)
        verify_saved_review(passed["a"][0], verified, self.context)
        self.assertEqual(verified, passed["a"][0])
        original["reason"] = "Different thesis"
        with self.assertRaises(ResearchError):
            verify_saved_review(passed["a"][0], original, self.context)

    def test_incomplete_review_or_redundant_pass_never_publishes_family(self):
        for mutation in (
            lambda rows: rows.pop(),
            lambda rows: rows[0]["components"].pop(),
            lambda rows: rows[0]["components"][0].update(assessment="redundant"),
            lambda rows: rows[0].update(material_risk_unresolved=True),
        ):
            family = {"a": [variant("rank(a)"), variant("ts_mean(a,20)")]}
            self.decisions.decide.side_effect = lambda task, req, **kw: self.respond(req, mutation)
            passed, failed = review_families(self.decisions, None, self.context, family)
            self.assertFalse(passed)
            self.assertEqual(failed["a"]["review_verdict"], "REVISE")
            self.assertTrue(all("signal_review" not in v["research"] for v in family["a"]))

    def test_review_packet_limit_never_splits_a_family(self):
        families = {name: [variant(f"rank({name})"), variant(f"ts_mean({name},20)"),
                           variant(f"ts_delta({name},20)")] for name in ("a", "b", "c")}
        self.decisions.decide.side_effect = lambda task, req, **kw: self.respond(req)
        passed, failed = review_families(self.decisions, None, self.context, families)
        self.assertEqual(set(passed), set(families))
        self.assertFalse(failed)
        requests = [call.args[1] for call in self.decisions.decide.call_args_list]
        self.assertEqual([len(req["variants"]) for req in requests], [6, 3])
        self.assertEqual([req["target_field_ids"] for req in requests], [["a", "b"], ["c"]])

    def test_reject_is_terminal_and_stop_prevents_call(self):
        family = {"a": [variant("rank(a)")]}
        self.decisions.decide.side_effect = lambda task, req, **kw: self.respond(
            req, lambda rows: rows[0].update(verdict="REJECT"))
        passed, failed = review_families(self.decisions, None, self.context, family)
        self.assertFalse(passed)
        self.assertEqual(failed["a"]["review_verdict"], "REJECT")
        self.decisions.reset_mock()
        with self.assertRaises(ResearchError):
            review_families(self.decisions, None, self.context, family, stopped=lambda: True)
        self.decisions.decide.assert_not_called()


if __name__ == "__main__":
    unittest.main()
