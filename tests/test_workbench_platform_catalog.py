"""Offline catalog selection contracts, no BRAIN login."""
import unittest
import json
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from workbench.platform.catalog import PlatformCatalog
from alpha_research.domain.platform_failures import CatalogRateLimitError


class PlatformCatalogTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        service = Mock()
        service.state_root = Path(temp.name)
        service.closing.is_set.return_value = False
        self.service = service
        self.catalog = PlatformCatalog(service)
        self.runtime = Mock()
        self.service.identity.namespace.return_value = "a" * 64
        self.runtime.transport.client.base_url = "https://api.worldquantbrain.com"
        self.runtime.origin = self.runtime.transport.client.base_url
        self.snapshots = {}
        self.runtime.snapshots.path_for.side_effect = lambda relative: service.state_root / relative
        def cached(path, expected, rows_key):
            record = self.snapshots.get(path)
            if record is None:
                return None, None, "missing"
            return record, "digest", None
        self.runtime.snapshots.cached.side_effect = cached
        self.runtime.setting_options.return_value = {"instrument_options": [
            {"InstrumentType": "EQUITY", "Region": "USA", "Delay": 1, "Universe": ["TOP3000", "TOP1000"]},
            {"InstrumentType": "EQUITY", "Region": "CHN", "Delay": 1, "Universe": ["TOP2000"]},
        ]}
        def pull(command, scope):
            rows = ([{"id": "a", "category": {"id": "analyst", "name": "Analyst"}}]
                    if scope["universe"] == "TOP3000" else
                    [{"id": "b", "category": {"id": "fundamental", "name": "Fundamental"}}])
            self._publish_fixture(scope, rows)
            return rows
        self.service.catalog_maintenance.pull.side_effect = pull
        self.service.catalog_maintenance.prepare.side_effect = pull
        service.catalog = self.runtime

    def _publish_fixture(self, scope, rows):
        path = self.service.state_root / "catalogs" / scope["region"] / str(scope["delay"]) / scope["universe"] / "datasets.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture", encoding="utf-8")
        self.snapshots[path] = {"metadata": {"fetched_at": datetime.now(timezone.utc).isoformat()},
                                "rows": rows}

    def test_native_field_query_uses_shared_transport_and_separate_filter_cache(self):
        from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
        scope = {"region":"USA", "delay":1, "universe":"TOP3000"}
        rows = [{"id":"x", "dataset":{"id":"a"}}]
        self._publish_fixture(scope, [{"id": "a"}])
        self.runtime.snapshots.account_namespace.return_value = "a" * 64
        self.runtime.snapshots.lease.return_value = nullcontext()
        query = CatalogQuery.create("get_datafields", {**scope, "dataset_id": "a"},
                                    self.runtime.transport.client.base_url)
        self.snapshots[self.service.state_root / query.relative] = {
            "fields": rows, "metadata": {"fetched_at": datetime.now(timezone.utc).isoformat(),
                                         "account_namespace": "a" * 64}}
        self.runtime.transport.paginate.return_value = rows
        filters = {"theme":"true", "alphaCount<":5, "coverage>":.8}
        params = {**scope, "dataset_id": "a", "filter_source": "platform",
                  "filters": {"theme": "1", "alpha_count_max": 5, "coverage_min": 80}}
        actual = self.catalog.fields(**params)
        self.assertEqual([row["id"] for row in actual["items"]], ["x"])
        self.assertEqual(actual["filter_cache_status"], "brain_api")
        self.runtime.transport.paginate.assert_called_once_with("/data-fields", {
            **scope, "instrumentType":"EQUITY", "dataset.id":"a", **filters})
        self.assertEqual(self.catalog.fields(**params)["filter_cache_status"], "file_cache")
        self.runtime.transport.paginate.assert_called_once()
        self.service.catalog_maintenance.prepare.assert_not_called()
        self.runtime.transport.paginate.return_value = [{"id":"foreign","dataset":{"id":"b"}}]
        self.service.catalog_maintenance.pull.side_effect = None
        self.service.catalog_maintenance.pull.return_value = rows
        from alpha_research.integrations.brain.common import PlatformError
        with self.assertRaises(PlatformError):
            self.catalog.fields(**params, refresh=True)

    def test_platform_cascades_and_union(self):
        rows = self.catalog.datasets("USA", 1, refresh=True)
        self.assertEqual([r["id"] for r in rows["datasets"]], ["a", "b"])
        self.assertEqual([r["id"] for r in self.catalog.datasets("USA", 1, "TOP3000")["datasets"]], ["a"])
        self.assertEqual([r["id"] for r in self.catalog.datasets("USA", 1, category="analyst")["datasets"]], ["a"])
        self.assertEqual(self.service.catalog_maintenance.pull.call_count, 2)
        with self.assertRaises(ValueError):
            self.catalog.datasets("CHN", 1, "TOP3000")

    def test_delay_zero_browse_does_not_expand_regular_admission(self):
        self.runtime.setting_options.return_value["instrument_options"].append({
            "InstrumentType": "EQUITY", "Region": "USA", "Delay": 0,
            "Universe": ["TOP3000"],
        })
        result = self.catalog.datasets("USA", 0, "TOP3000")
        self.assertEqual(result["delay"], 0)
        self.assertEqual([row["id"] for row in result["datasets"]], ["a"])
        with self.assertRaises(ValueError):
            self.catalog.validate_request("regular", {
                "region": "USA", "delay": 0, "universe": "TOP3000",
                "dataset_ids": ["a"],
            })

    def test_selected_dataset_revalidated(self):
        self.catalog.datasets("USA", 1, refresh=True)
        with self.assertRaises(ValueError):
            self.catalog.validate_request("regular", {"region": "USA", "universe": "TOP3000", "dataset_ids": ["b"]})
        from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
        for command, params in [
            ("get_operators", {}),
            ("get_dataset_details", {"dataset_id": "a"}),
            ("get_dataset_details", {"dataset_id": "b"}),
            ("get_datafields", {"region": "USA", "delay": 1, "universe": "TOP3000", "dataset_id": "a"}),
            ("get_datafields", {"region": "USA", "delay": 1, "universe": "TOP1000", "dataset_id": "b"}),
        ]:
            query = CatalogQuery.create(command, params, self.runtime.transport.client.base_url)
            self.snapshots[self.service.state_root / query.relative] = {
                query.rows_key: [{"id": params.get("dataset_id", "fixture")}]
            }
        self.catalog.validate_request("regular", {"region": "USA", "dataset_ids": ["a", "b"]})

    def test_settings_from_platform_only(self):
        result = self.catalog.settings()
        self.assertEqual(result["source"], "BRAIN")
        self.assertEqual({row["region"] for row in result["scopes"]}, {"USA", "CHN"})
        with self.assertRaises(ValueError):
            self.catalog.validate_request("regular", {"region": "UNKNOWN"})

    def test_catalog_failure_is_not_an_empty_success(self):
        self.service.catalog_maintenance.pull.side_effect = RuntimeError("fixture unavailable")
        with self.assertRaises(RuntimeError):
            self.catalog.datasets("USA", 1, "TOP3000", refresh=True)

    def test_rate_limited_miss_preserves_typed_error_and_valid_cache(self):
        cached = self.catalog.datasets("USA", 1, "TOP3000")
        self.service.catalog_maintenance.prepare.reset_mock()
        self.service.catalog_maintenance.prepare.side_effect = CatalogRateLimitError(30)
        with self.assertRaises(CatalogRateLimitError) as caught:
            self.catalog.datasets("USA", 1, "TOP1000")
        self.assertEqual(caught.exception.retry_after_seconds, 30)
        result = self.catalog.datasets("USA", 1, "TOP3000", category="analyst")
        self.assertEqual(result["datasets"], cached["datasets"])
        self.assertEqual(result["cache_status"], "file_cache")
        self.service.catalog_maintenance.prepare.assert_called_once()

    def test_restart_reads_files_and_preserves_fetched_time(self):
        first = self.catalog.datasets("USA", 1, "TOP3000", refresh=True)
        self.runtime.setting_options.reset_mock()
        self.service.catalog_maintenance.pull.reset_mock()
        second = PlatformCatalog(self.service).datasets("USA", 1, "TOP3000")
        self.assertEqual(first["datasets"], second["datasets"])
        self.assertEqual(first["observed_at"], second["observed_at"])
        self.runtime.setting_options.assert_not_called()
        self.service.catalog_maintenance.pull.assert_not_called()

    def test_expired_and_corrupt_files_refresh(self):
        self.catalog.settings()
        path = next(self.catalog.root.rglob("settings-*.json"))
        record = json.loads(path.read_text(encoding="utf-8"))
        from workbench.platform.catalog import _digest
        record["fetched_at"] = (datetime.now(timezone.utc) - timedelta(days=7, seconds=1)).isoformat()
        record["sha256"] = _digest({k: record[k] for k in ("value", "fetched_at", "identity")})
        path.write_text(json.dumps(record), encoding="utf-8")
        self.runtime.setting_options.reset_mock()
        self.catalog.settings()
        self.runtime.setting_options.assert_called_once()
        path.write_text("{invalid", encoding="utf-8")
        self.runtime.setting_options.reset_mock()
        self.catalog.settings()
        self.runtime.setting_options.assert_called_once()

    def test_refresh_and_account_isolation(self):
        self.catalog.settings()
        self.runtime.setting_options.reset_mock()
        self.catalog.settings(refresh=True)
        self.runtime.setting_options.assert_called_once()
        self.runtime.setting_options.reset_mock()
        self.service.identity.namespace.return_value = "b" * 64
        self.catalog.settings()
        self.runtime.setting_options.assert_called_once()
        self.assertEqual(len(list(self.catalog.root.rglob("settings-*.json"))), 2)

    def test_reuse_existing_snapshot_without_rewriting(self):
        path = self.service.state_root / "existing.json"
        path.write_text("original bytes", encoding="utf-8")
        self.runtime.snapshots.path_for.side_effect = None
        self.runtime.snapshots.path_for.return_value = path
        observed = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        self.runtime.snapshots.cached.side_effect = None
        self.runtime.snapshots.cached.return_value = (
            {"metadata": {"fetched_at": observed},
             "rows": [{"id": "a", "category": "analyst"}]}, "digest", None)
        result = self.catalog.datasets("USA", 1, "TOP3000")
        self.assertEqual(result["observed_at"], observed)
        self.service.catalog_maintenance.pull.assert_not_called()
        self.assertEqual(path.read_text(encoding="utf-8"), "original bytes")

    def test_refresh_failure_does_not_overwrite_valid_file(self):
        self.catalog.settings()
        path = next(self.catalog.root.rglob("settings-*.json"))
        original = path.read_bytes()
        self.runtime.setting_options.side_effect = RuntimeError("offline")
        with self.assertRaises(RuntimeError):
            self.catalog.settings(refresh=True)
        self.assertEqual(path.read_bytes(), original)
        self.catalog.settings()

    def test_catalog_cache_source_is_reported(self):
        first = self.catalog.settings()
        self.assertEqual(first["cache_status"], "brain_api")
        second = self.catalog.settings()
        self.assertEqual(second["cache_status"], "file_cache")

    def test_dataset_cache_source_and_hits_are_reported(self):
        first = self.catalog.datasets("USA", 1, refresh=True)
        self.assertEqual(first["cache_status"], "brain_api")
        self.assertEqual(first["cache_misses"], 2)
        second = self.catalog.datasets("USA", 1)
        self.assertEqual(second["cache_status"], "file_cache")
        self.assertEqual(second["cache_hits"], 2)
        self.assertEqual(second["cache_misses"], 0)

    def test_missing_categories_do_not_trigger_detail_fanout(self):
        def pull(command, scope):
            rows = [{"id": "uncategorized-1", "name": "One"},
                    {"id": "uncategorized-2", "name": "Two"}]
            self._publish_fixture(scope, rows)
            return rows
        self.service.catalog_maintenance.pull.side_effect = pull
        result = self.catalog.datasets("USA", 1, "TOP3000", refresh=True)
        self.assertEqual(result["uncategorized_count"], 2)
        # Only the settings read is dispatched; no detail call per Dataset.
        self.assertEqual(self.runtime.setting_options.call_count, 1)

    def test_missing_catalog_is_fetched_and_cached(self):
        self.catalog.settings()
        result = self.catalog.datasets("USA", 1)
        self.assertTrue(result["complete"])
        self.assertEqual(result["missing_universes"], [])
        self.assertEqual([row["id"] for row in result["datasets"]], ["a", "b"])
        self.assertEqual(self.service.catalog_maintenance.prepare.call_count, 2)
        self.service.catalog_maintenance.pull.assert_not_called()
        self.service.catalog_maintenance.prepare.reset_mock()
        cached = self.catalog.datasets("USA", 1)
        self.assertEqual(cached["datasets"], result["datasets"])
        self.service.catalog_maintenance.prepare.assert_not_called()

    def test_expired_dataset_cache_is_prepared_automatically(self):
        self.catalog.datasets("USA", 1, "TOP3000", refresh=True)
        path = next(self.catalog.root.rglob("datasets-*.json"))
        record = json.loads(path.read_text(encoding="utf-8"))
        from workbench.platform.catalog import _digest
        record["fetched_at"] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        record["sha256"] = _digest({k: record[k] for k in ("value", "fetched_at", "identity")})
        path.write_text(json.dumps(record), encoding="utf-8")
        self.snapshots.clear()
        self.service.catalog_maintenance.pull.reset_mock()
        result = self.catalog.datasets("USA", 1, "TOP3000")
        self.assertTrue(result["complete"])
        self.service.catalog_maintenance.prepare.assert_called_once_with(
            "get_datasets", {"region": "USA", "delay": 1, "universe": "TOP3000"})
        self.service.catalog_maintenance.pull.assert_not_called()

    def test_choice_cache_without_research_snapshot_prepares_canonical_copy(self):
        self.catalog.datasets("USA", 1, "TOP3000", refresh=True)
        self.snapshots.clear()
        self.service.catalog_maintenance.pull.reset_mock()
        result = self.catalog.datasets("USA", 1, "TOP3000")
        self.assertEqual(result["cache_status"], "brain_api")
        self.assertEqual([row["id"] for row in result["datasets"]], ["a"])
        self.assertTrue(result["complete"])
        self.service.catalog_maintenance.prepare.assert_called_once_with(
            "get_datasets", {"region": "USA", "delay": 1, "universe": "TOP3000"})
        self.service.catalog_maintenance.pull.assert_not_called()
