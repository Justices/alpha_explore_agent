"""Regression contracts for catalog stage diagnostics."""

from unittest import TestCase
from unittest.mock import patch

from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.platform_failures import PlatformError
from alpha_research.integrations.brain.catalog_error_codes import (
    CATALOG_FAILURE_STAGES,
    catalog_exception_kind,
    catalog_failure_stage,
    catalog_stage,
    classify_catalog_failure,
)
from tests.catalog_case import OPERATORS, CatalogCase


class CatalogStageDiagnosticTests(CatalogCase):

    def test_full_read_unexpected_platform_error_carries_stage(self):
        with patch.object(self.client,"request",side_effect=TypeError("hidden")):
            with self.assertRaises(PlatformError) as ctx:
                self.refresh(OPERATORS)
        self.assertEqual(catalog_failure_stage(ctx.exception),"CATALOG_REMOTE_OPERATORS")
        self.assertEqual(catalog_exception_kind(ctx.exception),"PLATFORM")


class CatalogErrorTests(TestCase):
    def test_inner_stage_wins_and_retains_exception(self):
        with self.assertRaises(PlatformError) as ctx:
            with catalog_stage("CATALOG_LOCK"):
                with catalog_stage("CATALOG_REMOTE_PAGINATION"):
                    raise PlatformError("platform catalog changed during pagination")
        self.assertEqual(catalog_failure_stage(ctx.exception), "CATALOG_REMOTE_PAGINATION")
        self.assertEqual(classify_catalog_failure(ctx.exception), "CATALOG_PAGE_COUNT_CHANGED")
        self.assertEqual(catalog_exception_kind(ctx.exception), "PLATFORM")
        self.assertNotIn("secret", str(ctx.exception))
        self.assertIn("CATALOG_LOCK", CATALOG_FAILURE_STAGES)

    def test_lock_failure_is_distinct_from_unexpected_exception(self):
        error=CatalogStorageError("CATALOG_BUSY")
        self.assertEqual(classify_catalog_failure(CatalogStorageError("DATABASE_UNAVAILABLE", "55P03")),
                         "CATALOG_DATABASE_UNAVAILABLE")
        self.assertEqual(classify_catalog_failure(error),"CATALOG_LOCK_UNAVAILABLE")
        self.assertEqual(catalog_exception_kind(error),"LOCK")
