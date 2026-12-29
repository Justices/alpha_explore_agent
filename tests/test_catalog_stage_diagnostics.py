"""Regression contracts for catalog stage diagnostics."""


from unittest.mock import patch

from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.platform_failures import GatewayError, PlatformError
from alpha_research.integrations.brain.catalog_error_codes import (
    CATALOG_FAILURE_STAGES,
    catalog_exception_kind,
    catalog_failure_stage,
    catalog_stage,
    classify_catalog_failure,
)
from alpha_research.workflows.regular.scope import discover_regular_scope
from tests.catalog_case import DATASETS, OPERATORS, CatalogCase
from tests.test_postgresql_catalog import SETTINGS


class CatalogStageDiagnosticTests(CatalogCase):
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

    def test_live_runtime_failure_marks_pagination_without_network(self):
        self.refresh(SETTINGS)
        exc=self.fail_fetch(DATASETS)
        self.assertEqual(catalog_failure_stage(exc),"CATALOG_REMOTE_PAGINATION")
        self.assertFalse(self.page(DATASETS)["complete"])

    def test_full_read_unexpected_platform_error_carries_stage(self):
        with patch.object(self.client,"request",side_effect=TypeError("hidden")):
            with self.assertRaises(PlatformError) as ctx:
                self.refresh(OPERATORS)
        self.assertEqual(catalog_failure_stage(ctx.exception),"CATALOG_REMOTE_OPERATORS")
        self.assertEqual(catalog_exception_kind(ctx.exception),"PLATFORM")

    def test_scope_propagates_only_allowlisted_fields(self):
        class GatewayStub:
            def call(self, cmd, **kwargs):
                if cmd == "get_platform_setting_options":
                    return {"instrument_options": [{
                        "InstrumentType": "EQUITY", "Region": "USA",
                        "Delay": 1, "Universe": ["TOP3000"]}]}
                if cmd == "get_datasets":
                    raise GatewayError("secret-sentinel", code="CATALOG_UNKNOWN",
                                       stage="CATALOG_SNAPSHOT_READ", kind="DATA_SHAPE")
                raise AssertionError("unexpected command")
        result = discover_regular_scope(GatewayStub(), region="USA", delay=1,
                                        universe="TOP3000", dataset_ids=["analyst10"])
        issue = result["unresolved"][0]
        self.assertEqual(issue["catalog_error_code"], "CATALOG_UNKNOWN")
        self.assertEqual(issue["catalog_error_stage"], "CATALOG_SNAPSHOT_READ")
        self.assertEqual(issue["catalog_error_kind"], "DATA_SHAPE")
        self.assertFalse(result["coverage_complete"])
        self.assertEqual(result["datasets"], [])
        self.assertNotIn("secret-sentinel", str(result))
