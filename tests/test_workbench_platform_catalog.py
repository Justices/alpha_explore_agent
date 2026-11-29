"""Offline catalog selection contracts, no BRAIN login."""
import unittest
from unittest.mock import Mock, patch
from workbench.platform_catalog import PlatformCatalog


class PlatformCatalogTests(unittest.TestCase):
    def setUp(self):
        service = Mock()
        service.closing.is_set.return_value = False
        self.catalog = PlatformCatalog(service)
        self.runtime = Mock()
        self.runtime.dispatch.return_value = {"instrument_options": [
            {"InstrumentType": "EQUITY", "Region": "USA", "Delay": 1, "Universe": ["TOP3000", "TOP1000"]},
            {"InstrumentType": "EQUITY", "Region": "CHN", "Delay": 1, "Universe": ["TOP2000"]},
        ]}
        self.runtime._scope.side_effect = lambda params: params
        self.runtime._paginate.side_effect = lambda path, scope: (
            [{"id": "a", "category": {"id": "analyst", "name": "Analyst"}}]
            if scope["universe"] == "TOP3000" else
            [{"id": "b", "category": {"id": "fundamental", "name": "Fundamental"}}])
        patcher = patch("workbench.platform_catalog.PlatformRuntime", return_value=self.runtime)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_platform_cascades_and_union(self):
        rows = self.catalog.datasets("USA", 1)
        self.assertEqual([r["id"] for r in rows["datasets"]], ["a", "b"])
        self.assertEqual([r["id"] for r in self.catalog.datasets("USA", 1, "TOP3000")["datasets"]], ["a"])
        self.assertEqual([r["id"] for r in self.catalog.datasets("USA", 1, category="analyst")["datasets"]], ["a"])
        self.assertEqual(self.runtime._paginate.call_count, 2)
        with self.assertRaises(ValueError):
            self.catalog.datasets("CHN", 1, "TOP3000")

    def test_selected_dataset_revalidated(self):
        with self.assertRaises(ValueError):
            self.catalog.validate_request("regular", {"region": "USA", "universe": "TOP3000", "dataset_ids": ["b"]})
        self.catalog.validate_request("regular", {"region": "USA", "dataset_ids": ["a", "b"]})

    def test_settings_from_platform_only(self):
        result = self.catalog.settings()
        self.assertEqual(result["source"], "BRAIN")
        self.assertEqual({row["region"] for row in result["scopes"]}, {"USA", "CHN"})
        with self.assertRaises(ValueError):
            self.catalog.validate_request("regular", {"region": "UNKNOWN"})

    def test_catalog_failure_is_not_an_empty_success(self):
        self.runtime._paginate.side_effect = RuntimeError("fixture unavailable")
        with self.assertRaises(RuntimeError):
            self.catalog.datasets("USA", 1, "TOP3000")
