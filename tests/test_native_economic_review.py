import unittest
from types import SimpleNamespace
from alpha_research.agents.decisions import DecisionIdentity, DecisionResult
from alpha_research.orchestration.execution.mock import native_review_fixture
from alpha_research.workflows.native_review import review_native


class NativeEconomicReviewTests(unittest.TestCase):
    def test_exact_parts_and_combined_gate(self):
        for mutation in ("none", "missing", "changed", "component", "risk"):
            with self.subTest(mutation=mutation):
                def invoke(request):
                    decision = native_review_fixture(request.context)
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
                        knowledge_pack={}, pack_path="pack.json")
                if mutation == "none":
                    self.assertEqual(run()["decision"]["overall_verdict"], "PASS")
                else:
                    with self.assertRaises(ValueError):
                        run()
