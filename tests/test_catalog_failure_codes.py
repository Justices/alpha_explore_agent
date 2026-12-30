"""Regression contracts for catalog failure codes."""

from unittest import TestCase

from alpha_research.domain.platform_failures import GatewayError, PlatformError
from alpha_research.integrations.brain.catalog_error_codes import (
    CATALOG_FAILURE_CODES,
    classify_catalog_failure,
)
from alpha_research.workflows.regular.scope import discover_regular_scope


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
                self.assertIn(code, CATALOG_FAILURE_CODES)
        self.assertEqual(classify_catalog_failure(OSError("secret file")), "CATALOG_LOCAL_IO_ERROR")
        self.assertEqual(classify_catalog_failure(ValueError("secret value")), "CATALOG_UNKNOWN")

    def test_scope_propagates_only_allowlisted_failure_details_and_stays_unresolved(self):
        class GatewayStub:
            def __init__(self, error):
                self.error = error

            def call(self, command, **kwargs):
                if command == "get_platform_setting_options":
                    return {"instrument_options": [{
                        "InstrumentType": "EQUITY", "Region": "USA",
                        "Delay": 1, "Universe": ["TOP3000"],
                    }]}
                if command == "get_datasets":
                    raise self.error
                raise AssertionError("unexpected command")

        for code, details in (
            ("CATALOG_PAGE_COUNT_CHANGED", {}),
            ("CATALOG_UNKNOWN", {"stage": "CATALOG_SNAPSHOT_READ", "kind": "DATA_SHAPE"}),
        ):
            with self.subTest(code=code):
                error = GatewayError("secret-sentinel", code=code, **details)
                result = discover_regular_scope(
                    GatewayStub(error), region="USA", delay=1,
                    universe="TOP3000", dataset_ids=["analyst10"],
                )
                self.assertFalse(result["coverage_complete"])
                self.assertEqual(result["datasets"], [])
                self.assertEqual(result["catalogs"], [])
                issue = result["unresolved"][0]
                self.assertEqual(issue["catalog_error_code"], code)
                for key, value in details.items():
                    self.assertEqual(issue["catalog_error_" + key], value)
                self.assertNotIn("secret-sentinel", str(result))
