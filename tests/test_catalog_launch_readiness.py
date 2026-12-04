"""Catalog setup must precede model work and preserve unresolved POST evidence."""
import json
import tempfile
import unittest
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

from alpha_research.config import DEFAULT_CONFIG
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.gateway import GatewayError
from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.state.capacity import SlotAdmissionError
from alpha_research.workflows.regular.scope_resolver import RegularScopeResolver
from tests.test_independent_runtime import FakeClient, settings_schema
from workbench.platform.catalog import PlatformCatalog


class CatalogLaunchReadinessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.client = FakeClient()
        self.account = BrainAccountRuntime(
            self.root / "state", client=self.client, snapshot_root=self.root / "knowledge"
        )
        self.addCleanup(self.account.close)
        self.maintenance = self.account.catalog_maintenance
        self.catalog = PlatformCatalog(self.account)
        self.scope = {"region": "GLB", "delay": 1, "universe": "TOP3000"}
        self.fields = {**self.scope, "dataset_id": "analyst69"}
        self.request = {**self.scope, "dataset_ids": ["analyst69"]}

    def snapshot_path(self, command, params):
        query = CatalogQuery.create(command, params, self.client.base_url)
        return self.account.snapshots.path_for(query.relative)

    def test_dataset_choices_alone_do_not_authorize_launch(self):
        self.catalog.datasets(**self.scope, refresh=True)
        self.client.calls.clear()
        with self.assertRaisesRegex(ValueError, "手动拉取") as error:
            self.catalog.validate_request("regular", self.request)
        self.assertIn("analyst69", str(error.exception))
        self.assertIn("TOP3000", str(error.exception))
        self.assertIn("算子", str(error.exception))
        self.assertEqual(self.client.calls, [])

    def test_complete_catalogs_authorize_without_refresh(self):
        self.catalog.datasets(**self.scope, refresh=True)
        self.catalog.pull_fields(**self.scope, dataset_ids=["analyst69"])
        self.catalog.pull_operators()
        before = {p: p.read_bytes() for p in (self.root / "knowledge").rglob("*.json")}
        self.client.calls.clear()
        self.catalog.validate_request("regular", self.request)
        self.catalog.validate_request("regular", self.scope)  # omitted means all Datasets
        self.assertEqual(self.client.calls, [])
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_pending_post_allows_only_missing_field_preparation(self):
        self.catalog.datasets(**self.scope, refresh=True)
        self.maintenance.pull("get_dataset_details", {"dataset_id": "analyst69"})
        detail = self.snapshot_path("get_dataset_details", {"dataset_id": "analyst69"})
        original = detail.read_bytes()
        marker = self.root / "unknown-progress.json"
        marker.write_text('{"status":"SUBMITTING","resume_url":null}', encoding="utf-8")
        marker_bytes = marker.read_bytes()
        self.maintenance.occupancy = lambda: {"pending": 1}
        self.client.calls.clear()
        result = self.catalog.pull_fields(**self.scope, dataset_ids=["analyst69"])
        self.assertEqual(result["items"][0]["field_count"], 1)
        self.assertEqual(detail.read_bytes(), original)
        self.assertEqual(marker.read_bytes(), marker_bytes)
        self.assertEqual([(c[0], c[1]) for c in self.client.calls], [("GET", "/data-fields")])
        self.assertEqual(self.maintenance.occupancy()["pending"], 1)

    def test_prepare_reuses_valid_snapshot_without_changing_bytes(self):
        self.maintenance.pull("get_datafields", self.fields)
        path = self.snapshot_path("get_datafields", self.fields)
        original = path.read_bytes()
        self.maintenance.occupancy = lambda: {"pending": 1}
        self.client.calls.clear()
        self.assertEqual(len(self.maintenance.prepare("get_datafields", self.fields)), 1)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.client.calls, [])

    def test_pending_post_blocks_stale_corrupt_or_wrong_account_overwrite(self):
        self.maintenance.pull("get_datafields", self.fields)
        path = self.snapshot_path("get_datafields", self.fields)
        good = json.loads(path.read_text(encoding="utf-8"))
        stale = deepcopy(good)
        stale["metadata"]["fetched_at"] = "2000-01-01T00:00:00+00:00"
        other = deepcopy(good)
        other["metadata"]["account_namespace"] = "other-account"
        self.maintenance.occupancy = lambda: {"pending": 1}
        for payload in ("{broken", json.dumps(stale), json.dumps(other)):
            with self.subTest(payload=payload[:20]):
                path.write_text(payload, encoding="utf-8")
                self.client.calls.clear()
                with self.assertRaisesRegex(PlatformError, "unresolved"):
                    self.maintenance.prepare("get_datafields", self.fields)
                self.assertEqual(path.read_text(encoding="utf-8"), payload)
                self.assertEqual(self.client.calls, [])

    def test_refresh_remains_blocked_even_for_missing_path(self):
        self.maintenance.occupancy = lambda: {"pending": 1}
        with self.assertRaisesRegex(PlatformError, "unresolved"):
            self.maintenance.pull("get_datafields", self.fields)
        self.assertEqual(self.client.calls, [])
        self.assertFalse(self.snapshot_path("get_datafields", self.fields).exists())

    def test_active_reservation_blocks_additive_preparation(self):
        self.account.allocator.acquire("active-task", 1, timeout=0)
        with self.assertRaises(SlotAdmissionError):
            self.maintenance.prepare("get_datafields", self.fields)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.account.allocator.snapshot()["reserved"], 1)

    def test_expired_catalog_cannot_authorize_launch(self):
        self.catalog.datasets(**self.scope, refresh=True)
        self.catalog.pull_fields(**self.scope, dataset_ids=["analyst69"])
        self.catalog.pull_operators()
        path = self.snapshot_path("get_datafields", self.fields)
        record = json.loads(path.read_text(encoding="utf-8"))
        record["metadata"]["fetched_at"] = "2000-01-01T00:00:00+00:00"
        path.write_text(json.dumps(record), encoding="utf-8")
        self.client.calls.clear()
        with self.assertRaisesRegex(ValueError, "TOP3000.*过期"):
            self.catalog.validate_request("regular", self.request)
        self.assertEqual(self.client.calls, [])

    def test_prepare_refreshes_stale_snapshot_when_no_occupancy(self):
        self.maintenance.pull("get_datafields", self.fields)
        path = self.snapshot_path("get_datafields", self.fields)
        path.write_text("{broken", encoding="utf-8")
        self.client.calls.clear()
        self.maintenance.prepare("get_datafields", self.fields)
        self.assertTrue(json.loads(path.read_text(encoding="utf-8"))["metadata"]["complete"])
        self.assertEqual([c[0] for c in self.client.calls], ["GET"])

    def test_missing_operators_can_be_prepared_with_pending_post(self):
        self.maintenance.occupancy = lambda: {"pending": 1}
        self.assertGreater(self.catalog.pull_operators()["operator_count"], 0)
        self.assertEqual([(c[0], c[1]) for c in self.client.calls], [("GET", "/operators")])


class CatalogCampaignFailureTests(unittest.TestCase):
    def test_missing_catalog_pauses_after_first_attempt_with_actionable_safe_message(self):
        from alpha_research.workflows.regular.campaign.aggregate import RegularCampaign
        from alpha_research.workflows.regular.campaign.runner import CampaignRunner
        with tempfile.TemporaryDirectory() as temp:
            items = [{"region": "ASI", "delay": 1, "universe": universe,
                      "dataset_id": "acquisition_model"}
                     for universe in ("MINVOL10M", "MINVOL1M", "TOP500")]
            campaign = RegularCampaign({
                "campaign_id": "fixture", "items": items, "completed": [], "plan": {},
                "request": {"objective": "research", "region": "ASI", "category": None,
                            "max_batches": None, "ppa_profile": False},
                "budget": {"limits": {"batches": 3}, "used": {"batches": 0},
                           "reserved": {"batches": 0}},
            })
            batches = Mock(active_batch_path=None)
            batches.execute.side_effect = GatewayError(
                "arbitrary-sensitive-exception", code="CATALOG_MANUAL_PULL_REQUIRED")
            runner = CampaignRunner(
                repository=Mock(), campaign=campaign, path=Path(temp) / "campaign.json",
                state_root=Path(temp), batches=batches, reviews=Mock(), gateway=Mock(),
                stop_flag=None, history=defaultdict(list), execution_context=None,
                emit_event=Mock(), iteration_ledger=Mock(), resume_campaign_id=None)
            with patch("alpha_research.workflows.regular.campaign.runner.write_progress") as progress:
                runner.execute(resume_batch=None, scope_options={}, fresh_dataset_proofs={})
            batches.execute.assert_called_once()
            self.assertEqual(campaign.record["status"], "unresolved")
            self.assertEqual(campaign.record["budget"]["used"]["batches"], 1)
            self.assertIn("手动拉取", campaign.record["error"])
            self.assertIn("ASI/D1/MINVOL10M", campaign.record["error"])
            self.assertNotIn("arbitrary-sensitive", json.dumps(campaign.record))
            messages = "\n".join(c.args[0] for c in progress.call_args_list)
            self.assertIn("目录未就绪", messages)
            self.assertNotIn("arbitrary-sensitive", messages)


class ScopeModelPrerequisiteTests(unittest.TestCase):
    def test_missing_catalog_stops_before_scope_model(self):
        for missing in ("get_datafields", "get_operators"):
            with self.subTest(missing=missing):
                config = deepcopy(DEFAULT_CONFIG)
                config["scope"] = {"region": "GLB", "delay": 1, "universe": "TOP3000"}
                gateway, decisions = Mock(), Mock()
                def call(command, **kwargs):
                    if command == missing:
                        raise GatewayError("opaque", code="CATALOG_MANUAL_PULL_REQUIRED")
                    return []
                gateway.call.side_effect = call
                resolver = RegularScopeResolver(gateway=gateway, config=config, decisions=decisions)
                with self.assertRaises(GatewayError):
                    resolver.resolve("research", identity=Mock(), dataset_id="analyst69",
                        dataset_scope_proof={"dataset_id": "analyst69", "detail_scope": config["scope"]}, options={
                        "instrument_options": [{"InstrumentType": "EQUITY", "Region": "GLB",
                                                "Delay": 1, "Universe": ["TOP3000"]}],
                        "simulation_settings_schema": settings_schema()})
                decisions.decide.assert_not_called()
                self.assertTrue(all(c.args[0] in {"get_datafields", "get_operators"}
                                    for c in gateway.call.call_args_list))

    def test_mismatched_campaign_proof_stops_before_fields_and_settings_model(self):
        from tests.test_research_agent import FakeGateway
        with tempfile.TemporaryDirectory() as temp:
            gateway, decisions = FakeGateway(temp), Mock()
            gateway.dataset_detail_scope_mismatch = True
            config = deepcopy(DEFAULT_CONFIG)
            config["scope"] = {"region": "GLB", "delay": 1, "universe": "TOP3000"}
            resolver = RegularScopeResolver(gateway=gateway, config=config, decisions=decisions)
            from alpha_research.workflows.regular.errors import ResearchError
            with self.assertRaisesRegex(ResearchError, "Dataset.*exact scope"):
                resolver.resolve("research", identity=Mock(), dataset_id="risk60",
                    dataset_scope_proof={"dataset_id": "risk60", "detail_scope": {
                        "region": "USA", "delay": 1, "universe": "TOP3000"}})
            self.assertNotIn("get_datafields", [name for name, _ in gateway.calls])
            decisions.decide.assert_not_called()


if __name__ == "__main__":
    unittest.main()
