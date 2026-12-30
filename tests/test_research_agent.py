"""A live-shaped catalog must bind fields, the native pool and the optimization source."""

from contextlib import nullcontext
from copy import deepcopy
import unittest
from unittest.mock import Mock

from alpha_research.application.database_application import DatabaseApplication
from alpha_research.cli_commands.parser import build_parser
from alpha_research.config import default_config
from alpha_research.domain.prestudy import prestudy_manifest
from alpha_research.state.fingerprint import fingerprint_json
from workbench.application.database_diagnostics import DiagnosticViews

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
            dict(item, id="yes"),
            dict(item, id="inactive", status="IS"),
            dict(item, id="delay", settings={"region": "USA", "delay": 0}),
            dict(item, id="region", settings={"region": "EUR", "delay": 1}),
        ]
        pool = self.catalog.super_scope("USA", 1)
        self.assertEqual([row["id"] for row in pool["eligible_alphas"]], ["yes"])
        for rows, code in (([], "SUPER_POOL_EMPTY"), ([dict(item, settings={})], "SUPER_POOL_INCOMPLETE"),
                           ([item], "SUPER_POOL_INCOMPLETE"),
                           ([dict(item, id="one", settings={"region": "USA"})], "SUPER_POOL_INCOMPLETE"),
                           ([dict(item, id="one"), dict(item, id="one", tags=["a"])], "SUPER_POOL_INCOMPLETE")):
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

    def test_prestudy_window_uses_global_eligible_indexes_before_filtering(self):
        a = dict(self.field, id="a", description="first")
        b = dict(self.field, id="b", type="VECTOR", description="second")
        self.rows = [dict(a, id="aa", type="GROUP"), dict(a, id="ab", description="  "),
                     b, self.field, a]
        db = Mock()
        db.knowledge.return_value.latest.return_value = {"status": "NOT_FOUND"}
        db.catalog_documents.side_effect = CatalogStorageError("CATALOG_NOT_FOUND")
        db.reader.diagnostics.return_value = []
        source = dict(kind="field_catalog", account_namespace="a"*64, scope=self.scope, dataset_id="demo",
                      sha256=fingerprint_json(self.rows), origin="https://example.invalid", observed_at="today")
        view = DiagnosticViews(db, dict(scope=self.scope, dataset={"id": "demo"}, rows=self.rows, evidence=source,
                                        snapshot_sha256=source["sha256"], observed_at=source["observed_at"]))
        profiles = Mock()
        profiles.replay_prestudy.return_value = None
        profiles.prestudy.side_effect = lambda payload, *args, **kwargs: dict(
            prestudy_manifest(payload), new_admission=True)
        config = Mock()
        config.snapshot.return_value = {"config": default_config()}
        app = DatabaseApplication(Mock(), config, self.catalog, lambda: nullcontext(profiles))

        def select(offset, count):
            args = build_parser().parse_args((
                "prestudy-fields --region USA --delay 1 --universe TOP --dataset demo "
                f"--field-offset {offset} --field-count {count} --simulation-slots 2 --allow-brain-simulation"
            ).split())
            result = app.start(args, None)
            return result["groups"][0]["field_refs"]

        for _ in range(2):
            page = view.fields({"field_type": "VECTOR"}, {})
            self.assertEqual(db.reader.diagnostics.call_args.args[0]["field_ids"], ["b"])
            self.assertEqual(page["prestudy_field_count"], 2)
            self.assertEqual([(r["id"], r["prestudy_index"]) for r in page["items"]], [("b", 1)])
            refs = [[row["id"], fingerprint_json(row)] for row in (a, b)]
            self.assertEqual(select(0, 2), refs)
            self.assertEqual(select(1, 1), refs[1:])
            self.rows.reverse()
        profiles.prestudy.reset_mock()
        for offset, count in ((1, 2), (2, 1), (4, 1)):
            with self.assertRaisesRegex(ValueError, "outside"):
                select(offset, count)
        self.rows = [self.field]
        with self.assertRaisesRegex(ValueError, "outside"):
            select(0, 1)
        profiles.prestudy.assert_not_called()

    def test_native_iteration_rejects_scope_conflicts_before_freezing_batch(self):
        from alpha_research.application.native_research_run import NativeResearchRun

        from alpha_research.domain.optimization import source_properties_digest

        source = dict(id="SRC", type="REGULAR", regular="rank(signal)", settings=self.scope)
        self.account.alpha.return_value = source
        inputs = dict(workflow="optimization", business_research_id="optimization:test", region="USA",
                      configuration={"properties_sha": source_properties_digest(source)},
                      request={"source_alpha_id": "SRC"})
        schedule = Mock()
        run = NativeResearchRun(None, inputs, {"scope": {"dataset_id": "different"}},
                                catalog=self.catalog, schedule=schedule, results=None,
                                assess=self.fail, check_stop=self.fail)
        with self.assertRaisesRegex(CatalogStorageError, "SOURCE_DATASET_UNRESOLVED"):
            run.native_iteration()
        run.request["dataset_id"] = "demo"
        with self.assertRaisesRegex(ValueError, "Dataset"):
            run.native_iteration()
        from alpha_research.domain.task_execution import TaskStorageError

        self.account.alpha.return_value = dict(source, regular="signal")
        with self.assertRaisesRegex(TaskStorageError, "OPTIMIZATION_SOURCE_CHANGED"):
            run.native_iteration()
        schedule.start_native.assert_not_called()

    def test_optimization_requires_all_parsed_fields_in_one_dataset(self):
        source = dict(regular={"code": "group_rank(rank(a-b), sector)"}, settings=self.scope)
        self.rows = [dict(self.field, id=n) for n in ("rank", "a", "b", "sector", "group_rank")]
        self.assertEqual(self.catalog.source_fields(source), ("fields-demo", ["a", "b"]))
        self.datasets.append("other")
        unconstrained = dict(source, settings=dict(self.scope, dataset_id=None))
        self.assertEqual(self.catalog.source_fields(unconstrained, dataset_id="demo"), ("fields-demo", ["a", "b"]))
        for value, selected in ((unconstrained, None), (source, "other")):
            with self.assertRaisesRegex(CatalogStorageError, "SOURCE_DATASET_UNRESOLVED"):
                self.catalog.source_fields(value, dataset_id=selected)
        for expr, names in (("rank(a-b)", ["a"]), ("rank(a-b)", ["rank"]),
                            ("rank(1)", ["rank"]), ("rank(a", ["a"]), ("", ["a"]), (None, ["a"])):
            self.rows = [dict(self.field, id=name) for name in names]
            with self.subTest(expr=expr, names=names), self.assertRaisesRegex(
                CatalogStorageError, "SOURCE_DATASET_UNRESOLVED"
            ):
                self.catalog.source_fields(dict(source, regular={"code": expr}))


class DatasetPageTests(unittest.TestCase):
    def setUp(self):
        from workbench.application.database_directory import DatabaseDirectory

        self.directory = DatabaseDirectory(Mock(), None)
        self.universes = ["TOP1000", "TOP3000"]
        self.directory.settings = lambda: {"scopes": [dict(region="USA", delay=1, universes=self.universes)]}
        self.directory.document = self.document

    def document(self, key, refresh):
        rows = [dict(id="analyst10", category={"id": "analyst", "name": "Analyst"})]
        if key.universe == "TOP1000":
            rows.append(dict(id="shared", category="analyst"))
        elif key.universe == "TOP3000":
            rows.append(dict(id="fundamental20", category="fundamental"))
        else:
            raise CatalogStorageError("CATALOG_NOT_CURRENT")
        return dict(rows=rows, metadata={"fetched_at": "t1"})

    def query(self, **kwargs):
        params = dict(region="USA", delay="1", page="1", page_size="20", direction="asc")
        return self.directory.query("/api/catalog/datasets", {**params, **kwargs})

    def test_merge_before_paging_preserves_all_universe_and_category_membership(self):
        result = self.query()
        self.assertTrue(result["complete"])
        self.assertIsNone(result["universe"])
        self.assertEqual(result["cache_status"], "postgresql")
        self.assertEqual(result["observed_at"], "t1")
        self.assertEqual([r["id"] for r in result["items"]], ["analyst10", "fundamental20", "shared"])
        self.assertEqual(result["items"][0]["universes"], self.universes)
        self.assertEqual([r["id"] for r in result["categories"]], ["analyst", "fundamental"])
        self.assertEqual(result["items"], result["datasets"])
        self.assertEqual(self.query(page_size="1", direction="desc")["items"][0]["id"], "shared")
        self.assertEqual(self.query(category="analyst")["total"], 2)

    def test_incomplete_universes_are_reported_without_losing_valid_rows(self):
        self.universes = ["TOP1000", "TOP5000", "TOP2000"]
        result = self.query()
        self.assertFalse(result["complete"])
        self.assertTrue(result["count_is_partial"])
        self.assertEqual(result["missing_universes"], ["TOP5000", "TOP2000"])
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["items"][0]["universes"], ["TOP1000"])
