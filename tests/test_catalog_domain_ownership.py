"""Catalog identity and failure diagnostics are domain-owned contracts."""


import unittest

from alpha_research.domain.catalog import category_matches as domain_category_matches
from alpha_research.domain.catalog import dataset_category as domain_dataset_category
from alpha_research.domain.platform_failures import (
    CATALOG_DRIVER_PHASES,
    CATALOG_FAILURE_STAGES,
)
from alpha_research.integrations.brain.catalog_discovery import (
    category_matches,
    dataset_category,
)
from alpha_research.integrations.brain.catalog_error_codes import (
    CATALOG_DRIVER_PHASES as AdapterDriverPhases,
)
from alpha_research.integrations.brain.catalog_error_codes import (
    CATALOG_FAILURE_STAGES as AdapterFailureStages,
)


class CatalogDomainOwnershipTests(unittest.TestCase):
    def test_integration_modules_reexport_domain_catalog_semantics(self):
        self.assertIs(dataset_category, domain_dataset_category)
        self.assertIs(category_matches, domain_category_matches)
        self.assertEqual(dataset_category({"id": "analyst", "name": "Analyst"}), "analyst")
        self.assertTrue(category_matches({"id": "analyst"}, "ANALYST"))

    def test_catalog_failure_stages_keep_domain_identity(self):
        self.assertIs(AdapterFailureStages, CATALOG_FAILURE_STAGES)
        self.assertIs(AdapterDriverPhases, CATALOG_DRIVER_PHASES)
