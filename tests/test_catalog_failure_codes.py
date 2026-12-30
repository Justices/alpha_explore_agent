"""Regression contracts for catalog failure codes."""

from unittest import TestCase

from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.platform_failures import PlatformError
from alpha_research.integrations.brain.catalog_error_codes import classify_catalog_failure


class CatalogFailureCodeTests(TestCase):
    def test_platform_error_categories_never_echo_upstream_text(self):
        examples = {
            "platform catalog changed during pagination": "CATALOG_PAGE_COUNT_CHANGED",
            "platform catalog contains duplicate records": "CATALOG_DUPLICATE_IDS",
            "platform catalog is incomplete": "CATALOG_PAGE_INCOMPLETE",
            "platform request returned HTTP 400": "CATALOG_REQUEST_REJECTED",
            "platform request returned HTTP 401": "CATALOG_AUTHORIZATION_REJECTED",
            "platform request returned HTTP 429": "CATALOG_RATE_LIMITED",
            "platform request returned HTTP 503": "CATALOG_UPSTREAM_ERROR",
            "platform request failed: ReadTimeout": "CATALOG_NETWORK_ERROR",
            "private-secret-sentinel": "CATALOG_UNKNOWN",
            "CATALOG_DUPLICATE_IDS; secret": "CATALOG_UNKNOWN",
        }
        for message, code in examples.items():
            with self.subTest(message=message):
                self.assertEqual(classify_catalog_failure(PlatformError(message)), code)
        self.assertEqual(classify_catalog_failure(OSError("secret file")), "CATALOG_LOCAL_IO_ERROR")
        self.assertEqual(classify_catalog_failure(ValueError("secret value")), "CATALOG_UNKNOWN")

    def test_catalog_lock_contention_is_distinct_from_database_unavailability(self):
        self.assertEqual(classify_catalog_failure(CatalogStorageError("CATALOG_BUSY")), "CATALOG_LOCK_UNAVAILABLE")
        self.assertEqual(
            classify_catalog_failure(CatalogStorageError("DATABASE_UNAVAILABLE", "55P03")),
            "CATALOG_DATABASE_UNAVAILABLE",
        )
