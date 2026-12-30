import unittest
from types import SimpleNamespace
from alpha_research.agents.decisions import DecisionIdentity, DecisionResult
from copy import deepcopy
from alpha_research.workflows.native_review import construct_reviewed_native, review_native


REVIEW = {
    "reviews": [
        {"part": part, "expression": expression, "verdict": "PASS", "reason": "Consistent ranking.",
         "hypothesis_consistent": True, "material_risk_unresolved": False, "risks": [],
         "components": [{"component_id": "c1", "operator": "rank", "assessment": "informative",
                         "contribution": "Normalize cross-sectional scores."}]}
        for part, expression in (("selection", "rank(a)"), ("combo", "rank(b)"))
    ],
    "overall_verdict": "PASS", "overall_reason": "Compatible selection and weighting.",
    "overall_hypothesis_consistent": True, "overall_material_risk_unresolved": False, "overall_risks": [],
}


class NativeEconomicReviewTests(unittest.TestCase):
    def test_exact_parts_and_combined_gate(self):
        for mutation in ("none", "missing", "changed", "component", "risk"):
            with self.subTest(mutation=mutation):
                def invoke(request):
                    decision = deepcopy(REVIEW)
                    if mutation == "missing":
                        decision["reviews"].pop()
                    elif mutation == "changed":
                        decision["reviews"][0]["expression"] = "rank(other)"
                    elif mutation == "component":
                        decision["reviews"][1]["components"][0]["assessment"] = "unsupported"
                    elif mutation == "risk":
                        decision["overall_material_risk_unresolved"] = True
                    return DecisionResult.create(request.identity, "review", decision)
                def run():
                    return review_native(
                        SimpleNamespace(invoke=invoke), DecisionIdentity.for_research("test"),
                        workflow="super", proposal={"selection": "rank(a)", "combo": "rank(b)",
                                                   "hypothesis": "test"},
                        settings={"region": "USA"}, evidence={"active_submitted_pool": []},
                        knowledge_pack={})
                if mutation == "none":
                    self.assertEqual(run()["decision"]["overall_verdict"], "PASS")
                else:
                    with self.assertRaises(ValueError):
                        run()

    def test_only_explicit_revision_reconstructs_once(self):
        for outcome in ("PASS", "REVISE", "REJECT", "repeat", "malformed", "settings"):
            with self.subTest(outcome=outcome):
                constructions, reviews = [], []

                def construct(feedback):
                    constructions.append(feedback)
                    return ({"selection": "rank(a)", "combo": "rank(b)",
                             "settings": {"region": "EUR" if outcome == "settings" and feedback else "USA"}},
                            {"valid": True})

                def invoke(request):
                    reviews.append(request.context)
                    decision = deepcopy(REVIEW)
                    if outcome in ("REVISE", "repeat", "settings") and (len(reviews) == 1 or outcome == "repeat"):
                        decision["overall_verdict"] = "REVISE"
                    elif outcome == "REJECT":
                        decision["reviews"][0]["verdict"] = "REJECT"
                    elif outcome == "malformed":
                        decision["reviews"].pop()
                    return DecisionResult.create(request.identity, "call-" + str(len(reviews)), decision)

                def review(proposal):
                    return review_native(SimpleNamespace(invoke=invoke),
                        DecisionIdentity.for_research("test"), workflow="super", proposal=proposal,
                        settings=proposal["settings"], evidence={}, knowledge_pack={})

                def run():
                    return construct_reviewed_native(construct, review, review_required=True)

                if outcome in ("PASS", "REVISE"):
                    proposal, _ = run()
                    self.assertEqual(proposal["economic_review"]["decision"]["overall_verdict"], "PASS")
                else:
                    with self.assertRaises(ValueError):
                        run()
                self.assertEqual(len(constructions), 2 if outcome in ("REVISE", "repeat", "settings") else 1)
                self.assertEqual(len(reviews), 2 if outcome in ("REVISE", "repeat") else 1)
                if len(constructions) == 2:
                    self.assertEqual(constructions[1]["native_review_feedback"]["model_call_id"], "call-1")

    def test_preparation_never_invokes_review_and_stop_prevents_revision(self):
        calls = []
        def construct(feedback):
            calls.append(feedback)
            return {"settings": {}}, {}
        def review(proposal):
            raise AssertionError("review forbidden")
        construct_reviewed_native(construct, review, review_required=False)
        self.assertEqual(calls, [{}])
        with self.assertRaisesRegex(ValueError, "stopped"):
            construct_reviewed_native(construct, review, review_required=True, stopped=lambda: True)
        self.assertEqual(calls, [{}, {}])
