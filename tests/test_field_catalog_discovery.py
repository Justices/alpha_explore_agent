"""Offline contracts for field-first, account-bound platform discovery."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from alpha_research.integrations.brain.catalog_discovery import FieldCatalogQuery
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.integrations.brain.runtime.catalog_snapshots import CatalogSnapshotRepository


class FieldDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.account = "a" * 64
        self.origin = "https://example.invalid"
        self.repository = CatalogSnapshotRepository(
            Path(self.directory.name), SimpleNamespace(namespace=lambda *args: self.account))
        self.calls = []
        self.rows = {
            "d1": [self.field("d1", "a"), self.field("d1", "b"), self.field("d1", "c", "VECTOR")],
            "d2": [self.field("d2", "a"), self.field("d2", "z")],
        }
        self.service = SimpleNamespace(
            catalog=SimpleNamespace(snapshots=self.repository, origin=self.origin,
                                    transport=SimpleNamespace(client=SimpleNamespace(base_url=self.origin))),
            catalog_maintenance=SimpleNamespace(prepare=self.prepare, pull=self.pull),
        )
        from alpha_research.integrations.brain.field_partition import FieldPartitionReader
        reader = FieldPartitionReader(self.repository, self.origin, self.service.catalog_maintenance)
        self.query = FieldCatalogQuery(reader, self.datasets)
        self.scope = {"region": "USA", "delay": 0, "universe": "TOP3000"}

    @staticmethod
    def field(dataset, name, kind="MATRIX"):
        return {"id": name, "dataset": {"id": dataset}, "type": kind,
                "description": "description " + name, "coverage": 0.0}

    def datasets(self, region, delay, universe, category, refresh=False):
        rows = [{"id": "d1", "name": "First", "categories": ["analyst"]},
                {"id": "d2", "name": "Second", "categories": ["fundamental"]}]
        return {"complete": True, "observed_at": "2026-12-13T00:00:00+00:00",
                "datasets": [row for row in rows if category is None or category in row["categories"]],
                "categories": [{"id": "analyst", "name": "Analyst"},
                               {"id": "fundamental", "name": "Fundamental"}]}

    def save(self, command, params):
        query = CatalogQuery.create(command, params, self.origin)
        with self.repository.lease():
            self.repository.save(query, self.rows[params["dataset_id"]])

    def prepare(self, command, params):
        self.calls.append(("prepare", params["dataset_id"]))
        self.save(command, params)
        return self.rows[params["dataset_id"]]

    def pull(self, command, params):
        self.calls.append(("pull", params["dataset_id"]))
        self.save(command, params)
        return self.rows[params["dataset_id"]]

    def get(self, **params):
        return self.query.query(**self.scope, **params)

    def test_partition_pagination_and_warm_cache(self):
        pages = []
        cursor = None
        while True:
            result = self.get(cursor=cursor, page_size=2)
            pages.append(result)
            cursor = result["next_cursor"]
            if cursor is None:
                break
            self.assertLess(len(pages), 4)
        self.assertEqual([(r["dataset_id"], r["id"]) for p in pages for r in p["items"]],
                         [("d1", "a"), ("d1", "b"), ("d1", "c"), ("d2", "a"), ("d2", "z")])
        self.assertEqual(self.calls, [("prepare", "d1"), ("prepare", "d2")])
        self.assertFalse(pages[0]["complete"])
        self.assertTrue(pages[-1]["complete"])
        self.assertEqual(pages[-1]["completed_partitions"], 2)
        self.assertIsNone(pages[-1]["total"])
        again = self.get(dataset_id="d1")
        self.assertEqual(again["total"], 3)
        self.assertEqual(again["cache_status"], "research_snapshot")
        self.assertEqual(len(self.calls), 2)

    def test_filtered_empty_partition_still_has_continuation(self):
        first = self.get(q="description z")
        self.assertEqual(first["items"], [])
        self.assertIsNotNone(first["next_cursor"])
        second = self.get(q="description z", cursor=first["next_cursor"])
        self.assertEqual([r["id"] for r in second["items"]], ["z"])
        self.assertTrue(second["complete"])

    def test_category_type_and_legacy_index(self):
        result = self.get(category="analyst", field_type="VECTOR")
        self.assertEqual([r["id"] for r in result["items"]], ["c"])
        self.assertEqual(result["items"][0]["prestudy_index"], 2)
        self.assertEqual(result["items"][0]["coverage"], 0.0)
        self.assertEqual(result["prestudy_field_count"], 3)
        self.assertEqual(len(result["items"][0]["definition_sha256"]), 64)
        self.assertEqual(result["total"], 1)
        self.assertEqual(self.calls, [("prepare", "d1")])

    def test_platform_metadata_filters_apply_before_pagination_and_bind_cursor(self):
        self.rows["d1"][0].update(coverage=.8, dateCoverage=.9, alphaCount=0,
                                  themes=[{"id":"sample","name":"Sample"}], underutilized=True, dateCreated="2026-01-02",
                                  userCount=81, pyramidMultiplier=1.5)
        self.rows["d1"][1].update(coverage=.9, dateCoverage=1, alphaCount=3,
                                  themes=[], underutilized=True, dateCreated="2026-01-03")
        filters = {"coverage_min": "80", "date_coverage_min": "90", "alpha_count_max": "3",
                   "underutilized": "1", "date_added_from": "2026-01-02"}
        first = self.get(dataset_id="d1", filters=filters, page_size=1)
        self.assertEqual(first["partition_total"], 2)
        self.assertEqual(first["items"][0]["id"], "a")
        self.assertEqual(first["items"][0]["alpha_count"], 0)
        self.assertEqual(first["items"][0]["date_created"], "2026-01-02")
        self.assertEqual(first["items"][0]["user_count"], 81)
        self.assertEqual(first["items"][0]["pyramid_multiplier"], 1.5)
        second = self.get(dataset_id="d1", filters=filters, page_size=1, cursor=first["next_cursor"])
        self.assertEqual(second["items"][0]["id"], "b")
        with self.assertRaises(ValueError):
            self.get(dataset_id="d1", filters={**filters, "theme": "1"}, page_size=1, cursor=first["next_cursor"])
        self.assertEqual(self.get(dataset_id="d1", filters={"theme": "1"})["total"], 1)
        self.assertEqual(self.get(dataset_id="d1", filters={"alpha_count_max": "0"})["total"], 1)
        self.assertEqual(self.calls, [("prepare", "d1")])

    def test_native_filter_membership_keeps_canonical_definitions_and_cursor(self):
        from alpha_research.state.fingerprint import fingerprint_json
        calls = []
        remote = [{**self.rows["d1"][0], "pyramidMultiplier":1.5, "userCount":81}, self.rows["d1"][1]]
        def native(scope, dataset, params, *, refresh):
            calls.append((scope, dataset, params, refresh))
            return remote, "2026-12-17T00:00:00Z", "file_cache"
        self.query.native_filter = native
        params = {"dataset_id":"d1", "filters":{"theme":"1"}, "filter_source":"platform", "page_size":1}
        first = self.get(**params)
        self.assertEqual(first["filter_source"], "platform")
        self.assertEqual(first["partition_total"], 2)
        self.assertEqual(first["items"][0]["definition_sha256"], fingerprint_json(self.rows["d1"][0]))
        self.assertEqual(first["items"][0]["pyramid_multiplier"], 1.5)
        self.assertEqual(first["items"][0]["user_count"], 81)
        self.assertEqual(first["metadata_source"], "platform_filter")
        self.assertEqual(first["pyramid_multiplier_missing_count"], 1)
        self.assertIsNone(self.get(dataset_id="d1")["items"][0]["pyramid_multiplier"])
        self.assertEqual(first["filter_metadata_missing"], {})
        second = self.get(**params, cursor=first["next_cursor"])
        self.assertEqual(second["items"][0]["id"], "b")
        self.assertEqual(calls[0][2], {"theme":"true"})
        self.assertEqual(self.calls, [("prepare","d1")])
        remote.pop()
        with self.assertRaises(ValueError):
            self.get(**params, cursor=first["next_cursor"])
        remote.append(self.field("d1","not-in-canonical"))
        with self.assertRaises(ValueError):
            self.get(**params)
        self.assertEqual(self.get(dataset_id="d1")["total"],3)

    def test_cursor_bound_to_filters_account_and_snapshot(self):
        first = self.get(dataset_id="d1", page_size=1)
        cursor = first["next_cursor"]
        with self.assertRaises(ValueError):
            self.get(dataset_id="d1", page_size=1, q="b", cursor=cursor)
        self.account = "b" * 64
        with self.assertRaises(ValueError):
            self.get(dataset_id="d1", page_size=1, cursor=cursor)
        self.account = "a" * 64
        self.rows["d1"][1]["description"] = "changed definition"
        self.save("get_datafields", {**self.scope, "dataset_id": "d1"})
        with self.assertRaises(ValueError):
            self.get(dataset_id="d1", page_size=1, cursor=cursor)

    def test_refresh_and_invalid_membership(self):
        first = self.get(dataset_id="d1")
        self.assertEqual(first["pyramid_multiplier_missing_count"], 3)
        self.rows["d1"][0]["pyramidMultiplier"] = 1.5
        result = self.get(dataset_id="d1", refresh=True)
        self.assertEqual(result["items"][0]["pyramid_multiplier"], 1.5)
        self.assertEqual(result["pyramid_multiplier_missing_count"], 2)
        self.assertNotEqual(first["snapshot_sha256"], result["snapshot_sha256"])
        self.assertEqual(result["cache_status"], "catalog_prepared")
        self.assertEqual(self.calls, [("prepare", "d1"), ("pull", "d1")])
        self.rows["d2"][0]["dataset"] = {"id": "wrong"}
        with self.assertRaises(PlatformError):
            self.get(dataset_id="d2")
        with self.assertRaises(ValueError):
            self.get(dataset_id="not-present")

    def test_retain_exact_field_evidence(self):
        evidence = self.query.partitions.read_partition(**self.scope, dataset="d1", retain=True)
        self.assertTrue(evidence["evidence"]["retained"])
        self.assertEqual(evidence["evidence"]["account_namespace"], self.account)
        digest = evidence["snapshot_sha256"]
        self.assertTrue(self.repository.version_path(digest).is_file())
        self.rows["d1"][0]["description"] = "new definition"
        self.save("get_datafields", {**self.scope, "dataset_id": "d1"})
        self.assertTrue(self.repository.version_path(digest).is_file())

    def test_archived_evidence_does_not_substitute_latest(self):
        evidence = self.query.partitions.read_partition(**self.scope, dataset="d1", retain=True)
        query = CatalogQuery.create("get_datafields", {**self.scope, "dataset_id": "d1"}, self.origin)
        digest = evidence["snapshot_sha256"]
        self.rows["d1"][0]["description"] = "changed"
        self.save("get_datafields", {**self.scope, "dataset_id": "d1"})
        historical = self.repository.verified_archive(digest, query.expected, query.rows_key)
        self.assertEqual(historical[query.rows_key][0]["description"], "description a")
        self.repository.version_path(digest).write_text("{}", encoding="utf-8")
        with self.assertRaises(PlatformError):
            self.repository.verified_archive(digest, query.expected, query.rows_key)

    def test_invalid_cursor_and_size(self):
        for cursor in ("bad", "a" * 301):
            with self.assertRaises(ValueError):
                self.get(cursor=cursor)
        with self.assertRaises(ValueError):
            self.get(page_size=101)
        with self.assertRaises(ValueError):
            self.get(refresh=True, cursor="anything")


if __name__ == "__main__":
    unittest.main()
