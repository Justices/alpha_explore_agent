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
    def test_only_settled_negative_assessments_authorize_another_iteration(self):
        from alpha_research.application.native_research_run import decide_native_iteration

        for candidate, preferred, action in (
            ("CANDIDATE", "NOT_PREFERRED", "continue"),
            ("METRICS_FAILED", "NOT_CANDIDATE", "continue"),
            ("CANDIDATE", "PREFERRED", "stop"),
            ("CANDIDATE", "PENDING_PREFERRED", "stop"),
            ("PAIRWISE_CONFLICT", "NOT_CANDIDATE", "stop"),
            ("SUPERSEDED", "NOT_CANDIDATE", "stop"),
            ("UNKNOWN", "NOT_CANDIDATE", "stop"),
        ):
            with self.subTest(candidate=candidate, preferred=preferred):
                assessment = dict(candidate_status=candidate, preferred_status=preferred)
                opts = dict(iteration=1, limit=2, child=False, recovery_only=False)
                self.assertEqual(decide_native_iteration(assessment, **opts)["action"], action)
                if action == "continue":
                    for constraints, reason in ((dict(child=True), "CHILD_COMPLETE"),
                                                (dict(recovery_only=True), "RECOVERY_ONLY"),
                                                (dict(limit=1), "ITERATION_LIMIT")):
                        decision = decide_native_iteration(assessment, **dict(opts, **constraints))
                        self.assertEqual((decision["action"], decision["reason"]), ("stop", reason))

    def test_optimization_must_change_the_definition_and_cite_frozen_evidence(self):
        from alpha_research.workflows.optimization.source import validate_experiment
        from alpha_research.workflows.optimization.contracts import OptimizationError

        source = dict(type="REGULAR", regular={"code": "z"})
        evidence = {"source_diagnosis": {"metrics": {}}}
        experiment = dict(target_category="performance", evidence_refs=["source_alpha"], expected_effect="Lower risk",
                          acceptable_tradeoffs="Lower coverage", falsification="Larger drawdown")
        proposal = dict(expression="rank(z)", changes=["Rank the signal"], experiment=experiment)
        validate_experiment(proposal, source, evidence)
        for update in (dict(expression=" z "), dict(changes=[]), dict(experiment=dict(experiment, falsification=" ")),
                       dict(experiment=dict(experiment, evidence_refs=["prior_optimization_findings"])),
                       dict(experiment=dict(experiment, evidence_refs=["source_diagnosis"]))):
            with self.subTest(update=update), self.assertRaises(OptimizationError):
                validate_experiment(dict(proposal, **update), source, evidence)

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
