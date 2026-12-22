"""Regression contracts for catalog on demand."""


from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from alpha_research.application.catalog_composition import open_catalog_inputs
from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.platform_failures import PlatformError
from alpha_research.integrations.brain.catalog_error_codes import (
    catalog_failure_stage,
    classify_catalog_failure,
)
from tests.catalog_case import DATASETS, FIELDS, OPERATORS, OWNER, SETTINGS, CatalogCase


class CatalogOnDemandTests(CatalogCase):
    def test_launch_checks_scope_without_fetching_research_catalogs(self):
        self.warm(DATASETS,["/simulations","/data-sets"])

    def test_admitted_task_fetches_only_requested_catalogs_and_reuses_them(self):
        self.register()
        self.warm(FIELDS,["/simulations","/data-sets","/data-fields"])

    def test_operator_version_is_shared_across_cases_and_refresh(self):
        self.preserve(OPERATORS)
        self.assertEqual(self.paths().count("/operators"),2)

    def test_concurrent_operator_tasks_fetch_once(self):
        self.parallel(OPERATORS,"/operators")

    def test_operator_task_pin_rejects_tampered_snapshot_for_new_case(self):
        self.reject_pin(OPERATORS,catalog_id=uuid4())

    def test_operator_rows_cannot_mutate_runtime_cache(self):
        _,doc=self.prepare(OPERATORS)
        doc["operators"].clear()
        self.assertEqual(len(self.prepare(OPERATORS)[1]["operators"]),2)

    def test_operator_hits_read_each_verified_pin_journal_only_once(self):
        use, saved=self.pin(OPERATORS)
        self.assertEqual(self.frozen(use,saved),saved)
        self.assertEqual(self.paths(),["/operators"])

    def test_operator_expired_task_pin_does_not_refresh_for_new_case(self):
        use,saved=self.pin(OPERATORS)
        self.invalidate(OPERATORS)
        self.assertEqual(self.frozen(use,saved),saved)
        self.assertEqual(self.paths(),["/operators"])

    def test_operator_observations_distinguish_lookup_sources_and_failure(self):
        self.warm(OPERATORS,["/operators"])
        self.fail_fetch(OPERATORS)
        self.assertTrue(self.page(OPERATORS)["complete"])

    def test_concurrent_tasks_share_one_fetch_and_keep_separate_references(self):
        self.parallel(FIELDS,"/data-fields")
        self.distinct_owners(FIELDS)
        self.assertEqual(self.paths().count("/data-fields"),1)

    def test_new_snapshot_does_not_change_existing_case_or_admission(self):
        self.preserve(FIELDS,members=("z",))

    def test_legacy_canonical_reference_survives_a_legitimate_refresh(self):
        self.preserve(DATASETS)

    def test_legacy_admission_holds_catalog_lease_until_evidence_is_read(self):
        use,saved=self.pin(FIELDS,("z","a"))
        with open_catalog_inputs(environment=self.env,readonly=True) as snapshot:
            first=snapshot.read_input(saved.evidence_id,OWNER,use)
            self.refresh(FIELDS)
            self.assertEqual(snapshot.read_input(saved.evidence_id,OWNER,use),first)

    def test_pinned_tampering_fails_without_fetching_a_replacement(self):
        self.reject_pin(FIELDS,project_id=uuid4())

    def test_expired_pinned_evidence_is_not_silently_replaced(self):
        use,saved=self.pin(FIELDS)
        self.invalidate(DATASETS)
        self.assertEqual(self.frozen(use,saved),saved)
        self.assertEqual(self.paths().count("/data-fields"),1)

    def test_historical_field_feedback_reads_only_original_archive(self):
        use,saved,_ = self.preserve(FIELDS,members=("a","z"),expire=True)
        self.assertEqual(self.frozen(use,saved).source_ordinals,(2,1))

    def test_missing_case_reference_cannot_rebind_to_new_catalog(self):
        use,saved=self.pin(DATASETS)
        self.refresh(DATASETS)
        with self.assertRaises(CatalogStorageError):
            self.frozen(use,replace(saved,evidence_id=uuid4()))

    def test_version_reference_requires_its_persistent_pin_record(self):
        use, saved = self.pin(FIELDS)
        with self.assertRaises(CatalogStorageError):
            self.frozen(replace(use,usage_key="not-pinned"),saved)

    def test_replacing_ref_with_another_valid_version_is_rejected(self):
        use,saved,fresh=self.preserve(FIELDS)
        with self.assertRaises(CatalogStorageError):
            self.frozen(replace(use,version=fresh),saved)

    def test_other_account_fetch_does_not_invalidate_original_account_evidence(self):
        self.reject_pin(FIELDS,account_id=uuid4())

    def test_legacy_case_with_saved_request_cannot_recreate_missing_evidence(self):
        use,saved=self.pin(FIELDS)
        with self.assertRaises(CatalogStorageError):
            self.frozen(use,saved,replace(OWNER,owner_id="missing-case"))
        self.assertEqual(self.paths().count("/data-fields"),1)

    def test_new_case_refreshes_expired_cache_without_touching_pending_simulation(self):
        self.pending_refresh(SETTINGS)

    def test_failed_fetch_leaves_no_case_reference_or_successful_snapshot(self):
        self.prepare(DATASETS)
        self.fail_fetch(FIELDS)
        self.assertFalse(self.page(FIELDS)["complete"])
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s"),0)

    def test_shared_service_reports_catalog_failure_without_remote_error_text(self):
        with patch.object(self.client,"request",side_effect=PlatformError("private-message")):
            with self.assertRaises(PlatformError) as error:
                self.prepare(SETTINGS)
        self.assertEqual(classify_catalog_failure(error.exception),"CATALOG_UNKNOWN")

    def test_gateway_reports_field_and_operator_progress_and_safe_errors(self):
        self.prepare(DATASETS)
        for key,stage in ((FIELDS,"CATALOG_REMOTE_PAGINATION"),(OPERATORS,"CATALOG_REMOTE_OPERATORS")):
            self.assertEqual(catalog_failure_stage(self.fail_fetch(key)),stage)
