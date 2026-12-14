from tests.portable_temp import TemporaryDirectory
import unittest
from pathlib import Path

from alpha_research.knowledge.field_profiles import FieldProfileRepository, catalog_profile


class FieldProfileCacheTests(unittest.TestCase):
    def test_catalog_only_is_not_measured(self):
        field = {"id": "x", "type": "MATRIX", "coverage": 0.8, "zeroFraction": 0}
        profile = catalog_profile(field)["diagnostics"]
        self.assertEqual(profile["nominal_coverage"]["status"], "CATALOG_ONLY")
        self.assertEqual(profile["nonzero_ratio"]["zero_fraction"], 0)
        self.assertEqual(profile["nonzero_ratio"]["status"], "PARTIAL")
        self.assertEqual(profile["distribution_shape"]["status"], "UNKNOWN")

    def test_field_reuse_and_scope_isolation(self):
        with TemporaryDirectory() as root:
            def repo(account="a" * 64, universe="TOP3000"):
                return FieldProfileRepository(Path(root).resolve(), account_namespace=account,
                    dataset_id="analyst10", scope={"region": "USA", "delay": 1, "universe": universe})
            field = {"id": "x", "type": "MATRIX", "coverage": 0.8}
            _, first, hit = repo().get_or_create(field)
            self.assertFalse(hit)
            _, second, hit = repo().get_or_create(field)
            self.assertTrue(hit)
            self.assertEqual(first, second)
            self.assertFalse(repo("b" * 64).get_or_create(field)[2])
            self.assertFalse(repo(universe="TOP1000").get_or_create(field)[2])
            self.assertFalse(repo().get_or_create({**field, "coverage": 0.9})[2])
