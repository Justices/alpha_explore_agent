"""Regression contracts for catalog launch readiness."""

from dataclasses import replace
from unittest.mock import patch

from alpha_research.domain.catalog_storage import (
    CatalogKey,
    CatalogStorageError,
)
from alpha_research.domain.platform_failures import PlatformError
from alpha_research.integrations.brain.catalog_error_codes import (
    classify_catalog_failure,
)
from tests.catalog_case import DATASETS, FIELDS, OPERATORS, OWNER, SETTINGS, CatalogCase


class CatalogLaunchReadinessTests(CatalogCase):
    def test_launch_reuses_scope_cache_without_preparing_research_dependencies(self):
        self.prepare(DATASETS)
        self.client.calls.clear()
        self.prepare(DATASETS)
        self.assertEqual(self.paths(), [])

    def test_launch_prepares_dataset_list_when_cache_is_empty(self):
        self.warm(DATASETS, ["/simulations", "/data-sets"])
        self.assertEqual(self.page(DATASETS)["total"], 1)

    def test_all_requested_universes_are_checked_without_fetching_any_fields(self):
        for universe in ("TOP", "ALT"):
            self.prepare(replace(DATASETS, universe=universe))
        self.assertEqual(self.paths(), ["/simulations", "/data-sets", "/data-sets"])

    def test_missing_fields_do_not_block_creating_a_task_from_valid_scope_cache(self):
        self.prepare(DATASETS)
        self.assertFalse(self.page(FIELDS)["complete"])
        self.assertEqual(self.register()["status"], "queued")

    def test_complete_catalogs_authorize_without_refresh(self):
        self.seed()
        self.refresh(OPERATORS)
        self.client.calls.clear()
        for key in (SETTINGS, DATASETS, FIELDS, OPERATORS):
            self.prepare(key)
        self.assertFalse(self.paths())

    def test_pending_post_does_not_prevent_reusing_or_preparing_fields(self):
        self.pending_refresh(FIELDS)

    def test_prepare_reuses_valid_snapshot_without_changing_bytes(self):
        use, saved = self.pin(FIELDS, ("a",))
        self.assertEqual(self.prepare(FIELDS)[0], use.version)
        self.assertEqual(self.frozen(use, saved).raw, saved.raw)

    def test_dataset_refresh_preserves_reserved_capacity(self):
        self.pending_refresh(DATASETS)

    def test_theme_refresh_preserves_reserved_capacity(self):
        self.pending_refresh(CatalogKey("themes"))

    def test_active_reservation_allows_additive_preparation(self):
        self.start()
        before = self.occupied()
        self.prepare(FIELDS)
        self.assertEqual(self.occupied(), before)
        self.assertGreater(before, 0)

    def test_launch_leaves_expired_fields_for_execution_time_preparation(self):
        self.seed()
        self.invalidate(FIELDS)
        self.register()
        self.assertFalse(self.page(FIELDS)["catalog_snapshot_fresh"])
        self.prepare(FIELDS)
        self.assertTrue(self.page(FIELDS)["catalog_snapshot_fresh"])

    def test_prepare_refreshes_stale_snapshot_when_no_occupancy(self):
        self.prepare(DATASETS)
        self.invalidate(DATASETS)
        self.prepare(DATASETS)
        self.assertEqual(self.paths().count("/data-sets"), 2)
        self.assertEqual(self.occupied(), 0)

    def test_missing_operators_can_be_prepared_with_pending_post(self):
        self.pending_refresh(OPERATORS)


class CatalogCampaignFailureTests(CatalogCase):
    def test_missing_catalog_pauses_after_first_attempt_with_actionable_safe_message(self):
        self.prepare(SETTINGS)
        self.assertEqual(classify_catalog_failure(self.fail_fetch(DATASETS)), "CATALOG_REQUEST_REJECTED")
        self.assertFalse(self.page(DATASETS)["complete"])

    def test_remote_catalog_failure_pauses_before_attempting_other_scopes(self):
        self.prepare(SETTINGS)
        with patch.object(
            self.client, "request", side_effect=PlatformError("platform request failed: hidden")
        ) as send:
            with self.assertRaises(PlatformError):
                self.prepare(DATASETS)
            self.assertEqual(send.call_count, 1)
        self.assertFalse(self.page(replace(DATASETS, universe="ALT"))["complete"])


class ScopeModelPrerequisiteTests(CatalogCase):
    def test_scope_model_does_not_preload_unused_field_or_operator_catalogs(self):
        self.warm(SETTINGS, ["/simulations"])
        self.assertFalse(self.page(OPERATORS)["complete"])

    def test_mismatched_campaign_proof_stops_before_fields_and_settings_model(self):
        use, saved = self.pin(DATASETS)
        with self.assertRaises(CatalogStorageError):
            self.frozen(use, saved, replace(OWNER, owner_id="other-campaign"))
        self.assertNotIn("/data-fields", self.paths())
