"""Regression contracts for canary field review."""


from tests.canary_case import CanaryCase
from tests.catalog_case import FIELDS


class CanaryFieldReviewTests(CanaryCase):
    def test_verified_field_and_static_alternatives_are_never_promoted(self):
        for row in self.alternative()["candidate_expressions"]:
            self.assertEqual(row["status"],"STATIC_PASS")
            self.assertFalse(row["simulation_authorized"] or row["substitution_approved"])

    def test_unverifiable_signature_is_blocked_even_if_ast_parses(self):
        self.assertEqual(self.static(ops=[{"name":"rank","scope":["REGULAR"]}])["status"],"STATIC_BLOCKED")

    def test_semantics_are_only_clues_never_equivalence(self):
        fact=self.alternative()["semantics"]
        self.assertEqual(fact["catalog_measure_clue"],"revision_count")
        self.assertEqual(fact["directionality_clue"],"upward_only")
        self.assertEqual(fact["economic_semantic_equivalence_to_source"],"UNVERIFIED")

    def test_prior_field_review_is_immutable_and_source_tampering_rejected(self):
        self.immutable(regular="rank(other)")

    def test_changed_catalog_cannot_overwrite_field_review(self):
        self.preserve(FIELDS)

    def test_cli_one_step_creates_missing_shortlist_without_gateway(self):
        self.assertFalse(self.static(smooth=True)["substitution_approved"])
        self.assertFalse(self.client.calls)
