"""Execution-time catalogs must preserve the evidence of every admitted case."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
import tempfile
from threading import Barrier, Event
from threading import Thread
import socket
import unittest
from unittest.mock import Mock, patch

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.integrations.brain.runtime.bindings import TaskCapacityBinding
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.simulation.ports import CaseBinding
from alpha_research.state.store import StopSignals, file_sha256
from alpha_research.integrations.brain.gateway import Gateway, GatewayError
from alpha_research.integrations.brain.service import RuntimeTransportServer
from alpha_research.progress import progress_destination
from tests.test_independent_runtime import FakeClient, Response
from workbench.platform.catalog import PlatformCatalog


class CatalogOnDemandTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.client = FakeClient()
        self.account = BrainAccountRuntime(
            self.root / "state", client=self.client,
            snapshot_root=self.root / "knowledge",
        )
        self.addCleanup(self.account.close)
        self.scope = {"region": "GLB", "delay": 1, "universe": "TOP3000"}
        self.fields = {**self.scope, "dataset_id": "analyst69"}
        self.query = CatalogQuery.create("get_datafields", self.fields, self.client.base_url)

    def task(self, name):
        self.account.allocator.acquire(name, 1, timeout=0)
        binding = TaskCapacityBinding(
            self.root / name, self.account.state_root, 1, name,
            name + "-launch", self.account.runtime_id,
        )
        return self.account.open_task(binding, stop_signals=StopSignals(self.root / name))

    def read(self, task, command="get_datafields", params=None, case="case_1"):
        return task.dispatch(command, {
            **(self.fields if params is None else params),
            "case_key": case, "run_id": "run_1",
        })

    def reference_path(self, task, case="case_1"):
        return (task.case(CaseBinding(case, "run_1")).workspace.run_root
                / self.query.relative.with_suffix(".ref.json"))

    def test_launch_checks_scope_without_fetching_research_catalogs(self):
        PlatformCatalog(self.account).validate_request(
            "regular", {**self.scope, "dataset_ids": ["analyst69"]},
        )
        self.assertEqual([call[:2] for call in self.client.calls], [
            ("OPTIONS", "/simulations"), ("GET", "/data-sets"),
        ])
        self.assertFalse(self.account.snapshots.path_for(self.query.relative).exists())

    def test_admitted_task_fetches_only_requested_catalogs_and_reuses_them(self):
        task = self.task("first")
        fields = self.read(task)
        self.assertEqual(fields[0]["id"], "field_a")
        self.assertEqual(self.read(task), fields)
        self.read(task, "get_operators", {})
        self.assertEqual([call[:2] for call in self.client.calls], [
            ("GET", "/data-fields"), ("GET", "/operators"),
        ])
        reference = json.loads(self.reference_path(task).read_text(encoding="utf-8"))
        self.assertNotEqual(Path(reference["snapshot_ref"]),
                            self.account.snapshots.path_for(self.query.relative))
        self.assertEqual(file_sha256(Path(reference["snapshot_ref"])), reference["sha256"])
        self.assertEqual(self.account.allocator.snapshot()["reserved"], 1)

    def test_operator_version_is_shared_across_cases_and_refresh(self):
        task = self.task("first")
        original = self.read(task, "get_operators", {})
        query = CatalogQuery.create("get_operators", {}, self.client.base_url)
        first_root = task.case(CaseBinding("case_1", "run_1")).workspace.run_root
        first_ref = (first_root / query.relative.with_suffix(".ref.json")).read_bytes()
        updated = deepcopy(original)
        updated[0]["description"] = "new operator metadata"
        with self.account.snapshots.lease():
            self.account.snapshots.save(query, updated)
        self.assertEqual(self.read(task, "get_operators", {}, case="case_2"), original)
        second_root = task.case(CaseBinding("case_2", "run_1")).workspace.run_root
        self.assertEqual((second_root / query.relative.with_suffix(".ref.json")).read_bytes(), first_ref)
        binding = task.binding
        task.close()
        restarted = self.account.open_task(binding, stop_signals=StopSignals(binding.state_root))
        self.assertEqual(self.read(restarted, "get_operators", {}, case="case_3"), original)
        other = self.task("second")
        self.assertEqual(self.read(other, "get_operators", {}), updated)
        self.assertEqual([call[:2] for call in self.client.calls], [("GET", "/operators")])

    def test_concurrent_operator_tasks_fetch_once(self):
        tasks = [self.task("first"), self.task("second")]
        start = Barrier(2)

        def read(task):
            start.wait(timeout=5)
            return self.read(task, "get_operators", {})

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(read, tasks))
        self.assertEqual(first, second)
        self.assertEqual([call[:2] for call in self.client.calls], [("GET", "/operators")])

    def test_operator_task_pin_rejects_tampered_snapshot_for_new_case(self):
        task = self.task("first")
        self.read(task, "get_operators", {})
        query = CatalogQuery.create("get_operators", {}, self.client.base_url)
        root = task.case(CaseBinding("case_1", "run_1")).workspace.run_root
        reference = json.loads((root / query.relative.with_suffix(".ref.json")).read_text(encoding="utf-8"))
        path = Path(reference["snapshot_ref"])
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        snapshot["operators"][0]["description"] = "tampered"
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        with self.assertRaises(PlatformError):
            self.read(task, "get_operators", {}, case="case_2")
        self.assertEqual([call[:2] for call in self.client.calls], [("GET", "/operators")])

    def test_operator_rows_cannot_mutate_runtime_cache(self):
        task = self.task("first")
        first = self.read(task, "get_operators", {})
        expected = deepcopy(first)
        first[0]["name"] = "mutated"
        for number in range(2, 102):
            self.assertEqual(self.read(task, "get_operators", {}, case=f"case_{number}"), expected)
        self.assertEqual([call[:2] for call in self.client.calls], [("GET", "/operators")])

    def test_operator_hits_read_each_verified_pin_journal_only_once(self):
        task = self.task("first")
        original = self.read(task, "get_operators", {})
        repository = self.account.snapshots
        with patch.object(repository, "_pins", wraps=repository._pins) as pins, \
                patch.object(repository, "archive", wraps=repository.archive) as archive:
            self.assertEqual(self.read(task, "get_operators", {}), original)
            self.assertEqual(pins.call_count, 1)
            pins.reset_mock()
            self.assertEqual(self.read(task, "get_operators", {}, case="case_2"), original)
            # New case: check absent case ref, read verified task pin,
            # and journal the new case binding. No re-read of the task pin.
            self.assertEqual(pins.call_count, 3)
            archive.assert_not_called()
        self.assertEqual([call[:2] for call in self.client.calls], [("GET", "/operators")])

    def test_operator_expired_task_pin_does_not_refresh_for_new_case(self):
        task = self.task("first")
        self.read(task, "get_operators", {})
        with patch.object(self.account.snapshots, "CATALOG_MAX_AGE", timedelta(seconds=-1)):
            with self.assertRaises(PlatformError):
                self.read(task, "get_operators", {}, case="case_2")
        self.assertEqual([call[:2] for call in self.client.calls], [("GET", "/operators")])

    def test_operator_observations_distinguish_lookup_sources_and_failure(self):
        first = self.task("first")
        self.read(first, "get_operators", {})
        self.read(first, "get_operators", {})
        self.read(first, "get_operators", {}, case="case_2")
        second = self.task("second")
        self.read(second, "get_operators", {})
        with patch.object(self.account.snapshots, "CATALOG_MAX_AGE", timedelta(seconds=-1)):
            with self.assertRaises(PlatformError):
                self.read(first, "get_operators", {}, case="case_3")

        def metrics(task):
            return {row["kind"]: row for row in task.observations.snapshot()
                    if row["endpoint"] == "OPERATORS"}

        observed = metrics(first)
        self.assertEqual(observed["catalog_lookup"]["count"], 4)
        self.assertEqual(observed["catalog_lookup"]["errors"], 1)
        for kind in ("catalog_platform_fetch", "catalog_case_hit", "catalog_task_hit"):
            self.assertEqual(observed[kind]["count"], 1)
        self.assertNotIn("catalog_shared_hit", observed)
        other = metrics(second)
        self.assertEqual(other["catalog_lookup"]["count"], 1)
        self.assertEqual(other["catalog_shared_hit"]["count"], 1)
        self.assertNotIn("catalog_platform_fetch", other)
        self.assertEqual([call[:2] for call in self.client.calls], [("GET", "/operators")])

    def test_concurrent_tasks_share_one_fetch_and_keep_separate_references(self):
        first, second = self.task("first"), self.task("second")
        start = Barrier(2)

        def read(task):
            start.wait(timeout=5)
            return self.read(task)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(read, [first, second]))
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(self.reference_path(first).read_bytes(),
                         self.reference_path(second).read_bytes())

    def test_new_snapshot_does_not_change_existing_case_or_admission(self):
        task = self.task("first")
        original = self.read(task)
        reference = self.reference_path(task).read_bytes()
        updated = deepcopy(original)
        updated[0]["description"] = "new platform description"
        with self.account.snapshots.lease():
            self.account.snapshots.save(self.query, updated)
        self.assertEqual(self.read(task), original)
        self.assertEqual(self.reference_path(task).read_bytes(), reference)
        self.assertEqual(self.read(task, case="case_2"), updated)
        admission = task.case(CaseBinding("case_1", "run_1")).submission.admission
        self.assertEqual(admission.admission_catalog(
            self.query.relative, self.query.expected, "fields", "field",
        )["fields"], original)

    def test_legacy_canonical_reference_survives_a_legitimate_refresh(self):
        self.account.catalog_maintenance.prepare("get_datafields", self.fields)
        task = self.task("first")
        path = self.account.snapshots.path_for(self.query.relative)
        original = json.loads(path.read_text(encoding="utf-8"))
        reference = self.reference_path(task)
        reference.parent.mkdir(parents=True, exist_ok=True)
        reference.write_text(json.dumps({
            "snapshot_ref": str(path), "sha256": file_sha256(path),
            "fetched_at": original["metadata"]["fetched_at"],
        }), encoding="utf-8")
        before = reference.read_bytes()
        updated = deepcopy(original["fields"])
        updated[0]["description"] = "new platform description"
        with patch.object(self.client, "request", return_value=Response({"count": 1, "results": updated})):
            self.account.catalog_maintenance.pull("get_datafields", self.fields)
        self.assertEqual(self.read(task), original["fields"])
        self.assertEqual(reference.read_bytes(), before)

    def test_legacy_admission_holds_catalog_lease_until_evidence_is_read(self):
        self.account.catalog_maintenance.prepare("get_datafields", self.fields)
        task = self.task("first")
        path = self.account.snapshots.path_for(self.query.relative)
        original = json.loads(path.read_text(encoding="utf-8"))
        reference = self.reference_path(task)
        reference.parent.mkdir(parents=True, exist_ok=True)
        reference.write_text(json.dumps({"snapshot_ref": str(path), "sha256": file_sha256(path),
            "fetched_at": original["metadata"]["fetched_at"]}), encoding="utf-8")
        reading, release, writing, written = Event(), Event(), Event(), Event()
        cached = self.account.snapshots.cached

        def observed_read(*args):
            reading.set()
            if not release.wait(5):
                raise TimeoutError("test did not release reader")
            return cached(*args)

        def update():
            writing.set()
            changed = deepcopy(original["fields"])
            changed[0]["description"] = "updated"
            with patch.object(self.client, "request", return_value=Response({"count": 1, "results": changed})):
                self.account.catalog_maintenance.pull("get_datafields", self.fields)
            written.set()

        admission = task.case(CaseBinding("case_1", "run_1")).submission.admission
        with ThreadPoolExecutor(max_workers=2) as pool:
            with patch.object(self.account.snapshots, "cached", side_effect=observed_read):
                reader = pool.submit(admission.admission_catalog,
                    self.query.relative, self.query.expected, "fields", "field")
                self.assertTrue(reading.wait(5))
                writer = pool.submit(update)
                try:
                    self.assertTrue(writing.wait(5))
                    writer_was_blocked = not written.wait(0.1)
                finally:
                    release.set()
                writer.result(timeout=5)
                self.assertTrue(writer_was_blocked, "refresh raced with legacy admission")
                self.assertEqual(reader.result(timeout=5)["fields"], original["fields"])

    def test_pinned_tampering_fails_without_fetching_a_replacement(self):
        task = self.task("first")
        self.read(task)
        reference = json.loads(self.reference_path(task).read_text(encoding="utf-8"))
        path = Path(reference["snapshot_ref"])
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        snapshot["fields"][0]["description"] = "tampered"
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        self.client.calls.clear()
        with self.assertRaises(PlatformError):
            self.read(task)
        with self.assertRaises(PlatformError):
            task.case(CaseBinding("case_1", "run_1")).submission.admission.admission_catalog(
                self.query.relative, self.query.expected, "fields", "field",
            )
        self.assertEqual(self.client.calls, [])

    def test_expired_pinned_evidence_is_not_silently_replaced(self):
        task = self.task("first")
        self.read(task)
        before = self.reference_path(task).read_bytes()
        self.client.calls.clear()
        with patch.object(self.account.snapshots, "CATALOG_MAX_AGE", timedelta(0)):
            with self.assertRaises(PlatformError):
                self.read(task)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.reference_path(task).read_bytes(), before)

    def test_historical_field_feedback_reads_only_original_archive(self):
        task = self.task("first")
        original = self.read(task)
        root = task.case(CaseBinding("case_1", "run_1")).workspace.run_root
        reference = json.loads(self.reference_path(task).read_text(encoding="utf-8"))
        updated = deepcopy(original)
        updated[0]["description"] = "new field definition"
        with self.account.snapshots.lease():
            self.account.snapshots.save(self.query, updated)
        self.client.calls.clear()
        catalog = PlatformCatalog(self.account)
        with patch.object(self.account.snapshots, "CATALOG_MAX_AGE", timedelta(0)):
            historical = catalog.historical_field_partition(root, **self.fields)
            self.assertEqual(historical["rows"], original)
            self.assertEqual(historical["snapshot_sha256"], reference["sha256"])
            self.assertTrue(historical["evidence"]["retained"])
            with self.assertRaises(PlatformError):
                self.read(task)
        (root / "catalog-pins.json").unlink()
        with self.assertRaises(PlatformError):
            catalog.historical_field_partition(root, **self.fields)
        self.assertEqual(self.client.calls, [])

    def test_missing_case_reference_cannot_rebind_to_new_catalog(self):
        task = self.task("first")
        original = self.read(task)
        updated = deepcopy(original)
        updated[0]["description"] = "replacement evidence"
        with self.account.snapshots.lease():
            self.account.snapshots.save(self.query, updated)
        self.reference_path(task).unlink()
        self.client.calls.clear()
        with self.assertRaises(PlatformError):
            self.read(task)
        self.assertFalse(self.reference_path(task).exists())
        self.assertEqual(self.client.calls, [])

    def test_version_reference_requires_its_persistent_pin_record(self):
        task = self.task("first")
        self.read(task)
        root = task.case(CaseBinding("case_1", "run_1")).workspace.run_root
        (root / "catalog-pins.json").unlink()
        self.client.calls.clear()
        with self.assertRaises(PlatformError):
            self.read(task)
        self.assertEqual(self.client.calls, [])

    def test_replacing_ref_with_another_valid_version_is_rejected(self):
        task = self.task("first")
        updated = deepcopy(self.read(task))
        updated[0]["description"] = "other evidence"
        with self.account.snapshots.lease():
            self.account.snapshots.save(self.query, updated)
        self.read(task, case="case_2")
        self.reference_path(task).write_bytes(self.reference_path(task, "case_2").read_bytes())
        self.client.calls.clear()
        with self.assertRaises(PlatformError):
            self.read(task)
        self.assertEqual(self.client.calls, [])

    def test_other_account_fetch_does_not_invalidate_original_account_evidence(self):
        task = self.task("first")
        original = self.read(task)
        client = FakeClient()
        client.catalog_account = "another-account"
        account = BrainAccountRuntime(self.root / "other" / "state", client=client,
                                      snapshot_root=self.root / "knowledge")
        self.addCleanup(account.close)
        account.allocator.acquire("other", 1, timeout=0)
        other = account.open_task(TaskCapacityBinding(
            account.state_root, account.state_root, 1, "other", "other-launch", account.runtime_id,
        ), stop_signals=StopSignals(account.state_root))
        self.read(other)
        self.assertEqual([call[:2] for call in client.calls], [("GET", "/data-fields")])
        self.assertEqual(self.read(task), original)
        reference = json.loads(self.reference_path(task).read_text(encoding="utf-8"))
        version = json.loads(Path(reference["snapshot_ref"]).read_text(encoding="utf-8"))
        self.assertEqual(version["metadata"]["account_namespace"], self.account.snapshots.account_namespace())

    def test_legacy_case_with_saved_request_cannot_recreate_missing_evidence(self):
        task = self.task("first")
        root = task.case(CaseBinding("case_1", "run_1")).workspace.require_case()
        (root / "batches").mkdir()
        (root / "batches" / "original.request.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(PlatformError):
            self.read(task)
        self.assertEqual(self.client.calls, [])

    def test_new_case_refreshes_expired_cache_without_touching_pending_simulation(self):
        self.account.catalog_maintenance.prepare("get_datafields", self.fields)
        canonical = self.account.snapshots.path_for(self.query.relative)
        snapshot = json.loads(canonical.read_text(encoding="utf-8"))
        snapshot["metadata"]["fetched_at"] = "2000-01-01T00:00:00+00:00"
        canonical.write_text(json.dumps(snapshot), encoding="utf-8")
        marker = self.root / "unknown-progress.json"
        marker.write_text('{"status":"SUBMITTING","resume_url":null}', encoding="utf-8")
        before = marker.read_bytes()
        task = self.task("first")
        with patch.object(self.account, "capacity_snapshot", return_value={"pending": 1}):
            self.assertEqual(self.read(task)[0]["id"], "field_a")
        self.assertEqual(marker.read_bytes(), before)
        self.assertEqual([call[:2] for call in self.client.calls],
                         [("GET", "/data-fields")] * 2)

    def test_failed_fetch_leaves_no_case_reference_or_successful_snapshot(self):
        task = self.task("first")
        with patch.object(self.client, "request", side_effect=PlatformError("platform request returned HTTP 503")):
            with self.assertRaises(PlatformError):
                self.read(task)
        self.assertFalse(self.reference_path(task).exists())
        self.assertFalse(self.account.snapshots.path_for(self.query.relative).exists())

    def test_shared_service_reports_catalog_failure_without_remote_error_text(self):
        task_id = "a" * 32
        self.account.allocator.acquire(task_id, 1, timeout=0)
        admission = Mock()
        admission.workspace.return_value = self.root / "first"
        with RuntimeTransportServer(self.account, "fixture-token", task_admission=admission) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with socket.create_connection(server.server_address, timeout=5) as connection:
                    with connection.makefile("rwb") as stream:
                        stream.write((json.dumps({"token": "fixture-token", "runtime_id": self.account.runtime_id,
                            "mode": "regular", "task_id": task_id, "launch_id": "b" * 32, "slots": 1}) + "\n").encode())
                        stream.flush()
                        self.assertTrue(json.loads(stream.readline())["ok"])
                        with patch.object(self.client, "request", side_effect=PlatformError("platform request returned HTTP 503")):
                            stream.write((json.dumps({"cmd": "get_datafields", **self.fields,
                                "case_key": "case_1", "run_id": "run_1"}) + "\n").encode())
                            stream.flush()
                            response = json.loads(stream.readline())
                        self.assertFalse(response["ok"])
                        self.assertEqual(response.get("error_code"), "CATALOG_UPSTREAM_ERROR")
                        self.assertEqual(response.get("error_stage"), "CATALOG_REMOTE_PAGINATION")
            finally:
                server.shutdown()
                worker.join(timeout=5)

    def test_gateway_reports_field_and_operator_progress_and_safe_errors(self):
        gateway = Gateway()
        gateway.proc = Mock()
        gateway.proc.poll.return_value = None
        events = []
        for command in ("get_datafields", "get_operators", "get_dataset_details"):
            with self.subTest(command=command), progress_destination(events.append):
                gateway._send = lambda _: {"ok": True, "result": []}
                gateway.call(command, **self.fields)
                gateway._send = lambda _: {"ok": False, "error": "private-secret-sentinel",
                                           "error_code": "CATALOG_UPSTREAM_ERROR"}
                with self.assertRaises(GatewayError) as caught:
                    gateway.call(command, **self.fields)
                self.assertEqual(caught.exception.code, "CATALOG_UPSTREAM_ERROR")
        messages = "\n".join(event["message"] for event in events)
        self.assertIn("字段目录", messages)
        self.assertIn("算子目录", messages)
        self.assertIn("TOP3000", messages)
        self.assertNotIn("private-secret-sentinel", messages)


if __name__ == "__main__":
    unittest.main()
