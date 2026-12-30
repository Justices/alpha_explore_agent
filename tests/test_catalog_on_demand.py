"""Regression contracts for catalog on demand."""

from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from alpha_research.application.database import database_scope
from alpha_research.state.postgresql.catalog_evidence import CatalogInputReader
from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.platform_failures import PlatformError
from alpha_research.integrations.brain.catalog_error_codes import classify_catalog_failure
from tests.catalog_case import DATASETS, FIELDS, OPERATORS, OWNER, CatalogCase
from tests.test_postgresql_catalog import SETTINGS


class CatalogOnDemandTests(CatalogCase):
    def test_admitted_task_fetches_only_requested_catalogs_and_reuses_them(self):
        self.register()
        self.warm(FIELDS,["/simulations","/data-sets","/data-fields"])

    def test_operator_version_is_shared_across_cases_and_refresh(self):
        self.preserve(OPERATORS)
        self.assertEqual(self.paths().count("/operators"),2)

    def test_concurrent_operator_tasks_fetch_once(self):
        self.parallel(OPERATORS,"/operators")

    def test_pinned_fields_and_operators_reject_foreign_or_changed_versions(self):
        for key in (FIELDS, OPERATORS):
            use, saved = self.pin(key)
            calls = list(self.client.calls)
            changes = {
                "account_id": uuid4(), "project_id": uuid4(),
                "catalog_id": uuid4(), "observed_at": None,
            }
            if key == FIELDS:
                changes["key"] = replace(FIELDS, universe="ALT")
            for field, value in changes.items():
                with self.subTest(catalog=key.kind, field=field):
                    version = replace(use.version, **{field: value})
                    with self.assertRaises(CatalogStorageError):
                        self.frozen(replace(use, version=version), saved)
                    self.assertEqual(self.client.calls, calls)
                    self.assertEqual(self.frozen(use, saved), saved)

    def test_operator_rows_cannot_mutate_runtime_cache(self):
        _,doc=self.prepare(OPERATORS)
        doc["operators"].clear()
        self.assertEqual(len(self.prepare(OPERATORS)[1]["operators"]),2)

    def test_pinned_operators_do_not_refetch_before_or_after_expiry(self):
        use, saved = self.pin(OPERATORS)
        self.assertEqual(self.frozen(use, saved), saved)
        self.assertEqual(self.paths(), ["/operators"])
        self.invalidate(OPERATORS)
        self.assertEqual(self.frozen(use, saved), saved)
        self.assertEqual(self.paths(), ["/operators"])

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

    def test_pinned_dataset_version_survives_a_refresh(self):
        self.preserve(DATASETS)

    def test_read_only_snapshot_sees_pinned_fields_across_concurrent_refresh(self):
        use,saved=self.pin(FIELDS,("z","a"))
        with database_scope(self.env) as db, db.role("EVIDENCE").transaction(readonly=True) as session:
            snapshot = CatalogInputReader(session)
            first=snapshot.read_input(saved.evidence_id,OWNER,use)
            self.refresh(FIELDS)
            self.assertEqual(snapshot.read_input(saved.evidence_id,OWNER,use),first)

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

    def test_replacing_ref_with_another_valid_version_is_rejected(self):
        use,saved,fresh=self.preserve(FIELDS)
        with self.assertRaises(CatalogStorageError):
            self.frozen(replace(use,version=fresh),saved)

    def test_pinned_fields_require_matching_owner_usage_and_evidence(self):
        use, saved = self.pin(FIELDS)
        for label, usage, evidence, owner in (
            ("owner", use, saved, replace(OWNER, owner_id="missing-case")),
            ("usage", replace(use, usage_key="not-pinned"), saved, OWNER),
            ("evidence", use, replace(saved, evidence_id=uuid4()), OWNER),
        ):
            with self.subTest(changed=label), self.assertRaises(CatalogStorageError):
                self.frozen(usage, evidence, owner)
        self.assertEqual(self.paths().count("/data-fields"), 1)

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

    def test_rejected_field_and_operator_requests_leave_catalogs_incomplete(self):
        self.prepare(DATASETS)
        for key in (FIELDS, OPERATORS):
            with self.subTest(key=key):
                self.assertEqual(classify_catalog_failure(self.fail_fetch(key)), "CATALOG_REQUEST_REJECTED")
                self.assertFalse(self.page(key)["complete"])

    def test_operator_read_wraps_unexpected_transport_error(self):
        with patch.object(self.client, "request", side_effect=TypeError("hidden")):
            with self.assertRaises(PlatformError) as error:
                self.refresh(OPERATORS)
        self.assertNotIn("hidden", str(error.exception))
