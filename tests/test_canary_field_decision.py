"""Regression contracts for canary field decision."""

from alpha_research.workflows.regular.canary import assessment as a
from alpha_research.workflows.regular.canary.service import CanaryError
from tests.canary_case import CanaryCase


class CanaryFieldDecisionTests(CanaryCase):
    def test_real_shape_no_material_gain_and_no_substitution(self):
        facts=[a.review_alternative(self.alternative(c),.2657) for c in (.2658,.2657,.26,.2,.19,.1)]
        self.assertEqual(max(f["gain_percentage_points"] for f in facts),.01)
        self.assertFalse(any(f["material_coverage_gain"] or f["automatic_substitution_allowed"] for f in facts))

    def test_larger_coverage_gain_only_triggers_manual_semantics_review(self):
        fact=a.review_alternative(self.alternative(.5),.2657)
        self.assertTrue(fact["material_coverage_gain"] and fact["requires_manual_review"])
        self.assertFalse(fact["simulation_authorized"] or fact["economic_equivalence_verified"])

    def test_existing_report_cannot_be_edited_to_grant_simulation(self):
        self.immutable(simulation_authorized=True)
        record=self.alternative()
        record["candidate_expressions"][0]["simulation_authorized"]=True
        with self.assertRaises(CanaryError): a.review_alternative(record,.2657)

    def test_inconsistent_upstream_review_refuses_decision(self):
        with self.assertRaisesRegex(CanaryError,"delta"): a.review_alternative(self.alternative(),.1)

    def test_static_passes_do_not_authorize_simulation_or_substitution(self):
        alternative = self.alternative()
        for row in alternative["candidate_expressions"]:
            self.assertEqual(row["status"], "STATIC_PASS")
            self.assertFalse(row["simulation_authorized"] or row["substitution_approved"])
        result = a.review_alternative(alternative, .2657)
        self.assertEqual(result["static_pass_count"], 2)
        self.assertFalse(result["simulation_authorized"])
        self.assertFalse(result["catalog_coverage_equivalent_to_alpha_coverage"])
        self.assertFalse(self.client.calls)

    def test_semantics_are_only_clues_never_equivalence(self):
        fact = self.alternative()["semantics"]
        self.assertEqual(fact["catalog_measure_clue"], "revision_count")
        self.assertEqual(fact["directionality_clue"], "upward_only")
        self.assertEqual(fact["economic_semantic_equivalence_to_source"], "UNVERIFIED")
