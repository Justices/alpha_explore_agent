"""Catalog maintenance shares versions, never research capacity or receipts."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.integrations.brain.runtime.bindings import TaskCapacityBinding
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.simulation.ports import CaseBinding
from alpha_research.state.store import StopSignals
from tests.test_independent_runtime import FakeClient, Response
from workbench.application.commands import WorkbenchCommands
from workbench.platform.catalog import PlatformCatalog


class ParallelCatalogMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.client = FakeClient()
        self.account = BrainAccountRuntime(
            self.root / "state", client=self.client, snapshot_root=self.root / "knowledge")
        self.addCleanup(self.account.close)
        self.scope = {"region": "GLB", "delay": 1, "universe": "TOP3000"}
        self.fields = {**self.scope, "dataset_id": "analyst69"}
        self.query = CatalogQuery.create("get_datafields", self.fields, self.client.base_url)
        self.catalog = PlatformCatalog(self.account)
        self.publications = {}
        identity = SimpleNamespace(source_type="LIVE", origin=self.client.base_url,
                                   account_namespace=self.account.snapshots.account_namespace())

        def refresh(key):
            doc = self.account.catalog_maintenance.fetch_complete(key, identity)
            self.publications[key.kind] = doc
            return {"count": doc.count, "version": doc}

        self.application = SimpleNamespace(supervisor=SimpleNamespace(lock=Lock()),
                                           catalog=SimpleNamespace(refresh=refresh))
        self.workspace = SimpleNamespace(account=self.account, catalog=self.catalog,
                                         open=lambda credentials: self.application)
        self.commands = WorkbenchCommands(self.workspace)

    def task(self, name):
        self.account.allocator.acquire(name, 1, timeout=0)
        binding = TaskCapacityBinding(self.root / name, self.account.state_root, 1,
                                      name, name + "-launch", self.account.runtime_id)
        return self.account.open_task(binding, stop_signals=StopSignals(self.root / name))

    def read_fields(self, task, case="original"):
        return task.dispatch("get_datafields", {**self.fields, "case_key": case, "run_id": "run"})

    def pending_receipt(self):
        path = self.account.state_root / "platform/cases/pending/sessions/run/batches/attempt.post_started.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"account_namespace": self.account.identity.namespace(),
                                    "request_sha256": "a" * 64}), encoding="utf-8")
        self.assertEqual(self.account.capacity_snapshot()["pending"], 1)
        return path

    def test_workbench_can_prepare_and_refresh_catalogs_while_two_tasks_run(self):
        self.task("first")
        self.task("second")
        before = self.account.allocator.snapshot()
        for request in ({"kind": "datasets", **self.scope},
                        {"kind": "operators"},
                        {"kind": "fields", **self.scope, "dataset_ids": ["analyst69"]}):
            with self.subTest(kind=request["kind"]):
                status, result = self.commands.execute("/api/catalog/pull", request, None)
                self.assertEqual(status, 200, result)
        self.assertEqual(self.account.allocator.snapshot(), before)
        self.assertEqual(set(self.publications), {"datasets", "operators", "fields"})
        self.assertFalse(self.account.snapshots.path_for(self.query.relative).exists())
        self.assertTrue(all(call[0] in {"GET", "OPTIONS"} for call in self.client.calls))

    def test_new_research_scope_can_fill_missing_cache_while_another_task_runs(self):
        self.task("first")
        self.catalog.validate_request("regular", {**self.scope, "dataset_ids": ["analyst69"]})
        self.assertEqual([call[:2] for call in self.client.calls], [
            ("OPTIONS", "/simulations"), ("GET", "/data-sets")])
        self.assertFalse(self.account.snapshots.path_for(self.query.relative).exists())

    def test_refresh_preserves_pinned_evidence_and_unknown_submission(self):
        first = self.task("first")
        original = self.read_fields(first)
        case = first.case(CaseBinding("original", "run"))
        ref_path = case.workspace.run_root / self.query.relative.with_suffix(".ref.json")
        reference = ref_path.read_bytes()
        version = Path(json.loads(reference)["snapshot_ref"])
        original_version = version.read_bytes()
        marker = self.pending_receipt()
        original_marker = marker.read_bytes()
        updated = deepcopy(original)
        updated[0]["description"] = "new catalog description"
        with patch.object(self.client, "request", return_value=Response({"count": 1, "results": updated})):
            self.account.catalog_maintenance.pull("get_datafields", self.fields)
        self.assertEqual(self.read_fields(first), original)
        self.assertEqual(ref_path.read_bytes(), reference)
        self.assertEqual(version.read_bytes(), original_version)
        self.assertEqual(marker.read_bytes(), original_marker)
        self.assertEqual(self.account.capacity_snapshot()["pending"], 1)
        self.assertEqual(case.submission.admission.admission_catalog(
            self.query.relative, self.query.expected, "fields", "field")["fields"], original)
        self.assertEqual(self.read_fields(self.task("second")), updated)

    def test_slow_refresh_does_not_hold_task_supervisor_or_slot_allocator(self):
        entered, release = Event(), Event()
        original_request = self.client.request

        def slow_request(method, path, **kwargs):
            if path == "/data-sets":
                entered.set()
                if not release.wait(10):
                    raise TimeoutError("test did not release catalog fetch")
            return original_request(method, path, **kwargs)

        with ThreadPoolExecutor(max_workers=2) as pool, patch.object(
                self.client, "request", side_effect=slow_request):
            refresh = pool.submit(self.commands.execute, "/api/catalog/pull",
                                  {"kind": "datasets", **self.scope}, None)
            try:
                self.assertTrue(entered.wait(5))
                acquired = self.application.supervisor.lock.acquire(blocking=False)
                if acquired:
                    self.application.supervisor.lock.release()
                self.assertTrue(acquired, "catalog network I/O held the task supervisor")
                admission = pool.submit(self.account.allocator.acquire, "parallel", 1, timeout=0)
                admission.result(timeout=2)
                self.assertEqual(self.account.allocator.snapshot()["reserved"], 1)
            finally:
                release.set()
            self.assertEqual(refresh.result(timeout=5)[0], 200)

    def test_failed_refresh_keeps_the_prior_snapshot_and_case_reference(self):
        task = self.task("first")
        self.read_fields(task)
        before = {path: path.read_bytes() for path in (self.root / "knowledge").rglob("*.json")}
        with patch.object(self.client, "request", side_effect=PlatformError("unavailable")):
            with self.assertRaises(PlatformError):
                self.account.catalog_maintenance.pull("get_datafields", self.fields)
        self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_shutdown_still_rejects_catalog_maintenance(self):
        self.account.begin_shutdown()
        with self.assertRaisesRegex(PlatformError, "closing"):
            self.account.catalog_maintenance.prepare("get_datafields", self.fields)
        self.assertEqual(self.client.calls, [])


if __name__ == "__main__":
    unittest.main()
