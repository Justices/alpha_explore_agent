"""A live-shaped catalog must bind fields, the native pool and the optimization source."""

from contextlib import nullcontext
from copy import deepcopy
import unittest
from unittest.mock import Mock

from alpha_research.application.database_catalog import DatabaseCatalog
from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.workflows.optimization.contracts import OptimizationError


class ResearchCatalogTests(unittest.TestCase):
    def setUp(self):
        self.scope = {"region": "USA", "universe": "TOP", "delay": 1, "dataset_id": "demo"}
        self.field = {"id": "signal", "type": "MATRIX", "dataset": {"id": "demo"}}
        self.rows = [self.field]
        self.datasets = ["demo"]
        self.options = [{"InstrumentType": "EQUITY", "Region": "USA", "Delay": 1}]
        self.account = Mock()
        reader = Mock()
        reader.status.return_value = "v1", {"catalog_fresh": True, "catalog_snapshot_fresh": True}
        reader.document.side_effect = self.document
        self.catalog = DatabaseCatalog(lambda: nullcontext(reader), self.fail, self.account)

    def document(self, key, *, choice):
        if key.kind == "settings":
            return "v1", {
                "instrument_options": self.options,
                "simulation_settings_schema": dict.fromkeys(
                    ("selectionHandling", "selectionLimit", "componentActivation")
                ),
            }
        if key.kind == "datasets":
            return "v1", {"rows": [{"id": name} for name in self.datasets]}
        self.assertEqual(key.kind, "fields")
        return "fields-" + key.dataset_id, {"fields": self.rows}

    def test_optional_metadata_is_allowed_but_invalid_or_foreign_fields_are_not(self):
        self.rows += [
            dict(self.field, id="vector", type="VECTOR", coverage=0.5, dateCoverage=1, alphaCount=800),
            dict(self.field, id="wrong", dataset="elsewhere"),
            dict(self.field, id="unknown", dataset=None),
            dict(self.field, id="group", type="GROUP"),
            dict(self.field, id="sparse", coverage=0.49),
            dict(self.field, id="short", dateCoverage=0.49),
            dict(self.field, id="crowded", alphaCount=801),
            dict(self.field, id="bad", coverage=True),
        ]
        version, fields = self.catalog.pool(self.scope)
        self.assertEqual(version, "fields-demo")
        self.assertCountEqual(fields, ["signal", "vector"])
        self.assertEqual(self.account.mock_calls, [])

    def test_pool_limit_and_empty_results_never_expand_scope(self):
        self.rows = [dict(self.field, id=f"f{i}") for i in range(101)]
        eligible = {row["id"] for row in self.rows}
        for _ in range(2):
            version, fields = self.catalog.pool(self.scope)
            self.assertEqual(version, "fields-demo")
            self.assertEqual(len(fields), 100)
            self.assertEqual(len(set(fields)), len(fields))
            self.assertTrue(set(fields) <= eligible)
        for excluded in (dict(self.field, alphaCount=801), dict(self.field, dataset="other")):
            with self.subTest(excluded=excluded):
                self.rows = [excluded]
                with self.assertRaisesRegex(CatalogStorageError, "NO_ELIGIBLE_FIELDS"):
                    self.catalog.pool(self.scope)
        self.assertEqual(self.account.mock_calls, [])

    def test_super_pool_filters_status_region_and_delay_and_fails_closed_on_gaps(self):
        item = {"status": "ACTIVE", "settings": {"region": "USA", "delay": 1}}
        self.account.submitted.return_value = [
            dict(item, id="yes"),
            dict(item, id="inactive", status="IS"),
            dict(item, id="delay", settings={"region": "USA", "delay": 0}),
            dict(item, id="region", settings={"region": "EUR", "delay": 1}),
        ]
        pool = self.catalog.super_scope("USA", 1)
        self.assertEqual([row["id"] for row in pool["eligible_alphas"]], ["yes"])
        for rows, code in (([], "SUPER_POOL_EMPTY"), ([dict(item, settings={})], "SUPER_POOL_INCOMPLETE")):
            with self.subTest(code=code), self.assertRaisesRegex(CatalogStorageError, code):
                self.account.submitted.return_value = rows
                self.catalog.super_scope("USA", 1)

    def test_optimization_reads_exact_source_and_rejects_identity_or_family_drift(self):
        for kind, definition in (
            ("REGULAR", {"regular": {"code": "rank(signal)"}}),
            ("SUPER", {"selection": {"code": "turnover"}, "combo": {"code": "1"}}),
        ):
            source = {"type": kind, "id": "SRC", "settings": {"region": "USA"}, **definition}
            original = deepcopy(source)
            with self.subTest(family=kind):
                self.account.alpha.return_value = source
                self.assertEqual(self.catalog.source("SRC", None), original)
                with self.assertRaises(OptimizationError):
                    self.catalog.source("SRC", "EUR")
                self.assertEqual(source, original)
                for change in (
                    {"id": "OTHER"},
                    {"type": "UNKNOWN"},
                    {"settings": {}},
                    {next(iter(definition)): {"code": ""}},
                ):
                    with self.subTest(change=change), self.assertRaises(OptimizationError):
                        self.account.alpha.return_value = {**source, **change}
                        self.catalog.source("SRC", None)
        self.assertEqual({call[0] for call in self.account.mock_calls}, {"alpha"})

    def test_source_fields_require_unambiguous_dataset_and_whole_tokens(self):
        source = {"regular": {"code": "rank(signal)"}, "settings": self.scope}
        self.datasets = ["other", "demo"]
        self.rows.append(dict(self.field, id="sig"))
        self.assertEqual(self.catalog.source_fields(source), ("fields-demo", ["signal"]))
        for dataset in (None, "missing"):
            with (
                self.subTest(dataset=dataset),
                self.assertRaisesRegex(CatalogStorageError, "SOURCE_DATASET_UNRESOLVED"),
            ):
                self.catalog.source_fields(dict(source, settings=dict(self.scope, dataset_id=dataset)))
