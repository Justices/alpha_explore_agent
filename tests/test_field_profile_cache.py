"""Regression contracts for field profile cache."""


from uuid import uuid4

from alpha_research.knowledge.field_profiles import catalog_profile
from tests.profile_case import ProfileCase


class FieldProfileCacheTests(ProfileCase):
    def test_catalog_only_is_not_measured(self):
        field = {"id": "x", "type": "MATRIX", "coverage": 0.8, "zeroFraction": 0}
        profile = catalog_profile(field)["diagnostics"]
        self.assertEqual(profile["nominal_coverage"]["status"], "CATALOG_ONLY")
        self.assertEqual(profile["nonzero_ratio"]["zero_fraction"], 0)
        self.assertEqual(profile["nonzero_ratio"]["status"], "PARTIAL")
        self.assertEqual(profile["distribution_shape"]["status"], "UNKNOWN")

    def test_field_reuse_and_scope_isolation(self):
        self.reuse()
        self.reject_pin(account_id=uuid4())
