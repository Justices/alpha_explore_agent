"""Regression contracts for canary shortlist."""


from uuid import uuid4

from alpha_research.workflows.regular.canary import assessment as a
from tests.canary_case import CanaryCase


class RoundTwoShortlistTests(CanaryCase):
    def test_prioritization_does_not_claim_real_performance_or_simulation_permission(self):
        row=a.review_alternative(self.alternative(),.2657)
        self.assertFalse(row["simulation_authorized"])
        self.assertFalse(row["catalog_coverage_equivalent_to_alpha_coverage"])

    def test_related_fields_are_only_grounded_catalog_rows_without_auto_substitution(self):
        other=dict(self.field,id="revision_count")
        rows,n=a._related_ebitda_revision_fields(self.save([self.field,other,dict(other,type="VECTOR"),dict(other,dataset="other")]),.2657)
        self.assertEqual(n,1)
        self.assertEqual(rows[0]["id"],other["id"])
        self.assertFalse(rows[0]["substitution_approved"] or rows[0]["semantic_equivalence_verified"])

    def test_tampered_stored_design_rejected_and_shortlist_not_created(self):
        self.immutable(design={"eligible":True})
        self.reject_pin(project_id=uuid4())

    def test_no_gateway_credentials_model_or_simulation_required(self):
        self.assertEqual(a._related_ebitda_revision_fields(self.save([self.field]),.2657),([],0))
        self.assertFalse(self.client.calls)

    def test_prior_shortlist_immutable(self):
        self.immutable(shortlist=["unverified"])
