"""Regression contracts for field catalog discovery."""


import json
from dataclasses import replace

from alpha_research.domain.catalog_storage import (
    CatalogStorageError,
)
from tests.catalog_case import DATASETS, FIELDS, CatalogCase


class FieldDiscoveryTests(CatalogCase):
    def test_partition_pagination_and_warm_cache(self):
        self.warm(FIELDS,["/simulations","/data-sets","/data-fields"])
        self.assertEqual(self.page(FIELDS,limit=1,offset=1)["rows"][0]["field_id"],"a")

    def test_filtered_empty_partition_still_has_continuation(self):
        self.seed()
        self.assertEqual(self.page(FIELDS,offset=2)["rows"],[])
        self.assertEqual(self.page(FIELDS,offset=2)["total"],2)

    def test_category_type_and_legacy_index(self):
        self.seed()
        self.assertEqual(self.page(DATASETS)["rows"][0]["category_id"],"analyst")
        self.assertEqual([r["storage_type"] for r in self.page(FIELDS)["rows"]],["MATRIX","VECTOR"])

    def test_platform_metadata_filters_apply_before_pagination_and_bind_cursor(self):
        self.seed()
        a,b=self.page(FIELDS)["rows"]
        self.assertEqual(a["coverage"],0)
        self.assertIsNone(b["coverage"])
        self.assertIn("coverage",b["invalid_keys"])

    def test_native_filter_membership_keeps_canonical_definitions_and_cursor(self):
        self.seed()
        a,b=self.page(FIELDS)["rows"]
        self.assertFalse(a["has_theme"])
        self.assertTrue(b["has_theme"])
        self.assertEqual(self.page(FIELDS,offset=1)["rows"],[b])

    def test_cursor_bound_to_filters_account_and_snapshot(self):
        self.reject_pin(FIELDS,key=replace(FIELDS,universe="ALT"))

    def test_refresh_and_invalid_membership(self):
        use,saved=self.pin(FIELDS,("z",))
        with self.assertRaises(CatalogStorageError):
            self.frozen(replace(use,members=("missing",)),saved)

    def test_retain_exact_field_evidence(self):
        use,saved=self.pin(FIELDS,("a","z"))
        self.assertEqual([x["id"] for x in json.loads(self.frozen(use,saved).raw)],["a","z"])

    def test_archived_evidence_does_not_substitute_latest(self):
        self.preserve(FIELDS,members=("z","a"))

    def test_invalid_cursor_and_size(self):
        self.seed()
        for opts in (dict(offset=-1),dict(limit=True),dict(limit=1001),dict(limit=0)):
            with self.assertRaisesRegex(CatalogStorageError,"INVALID_CATALOG_PAGE"):
                self.page(FIELDS,**opts)
