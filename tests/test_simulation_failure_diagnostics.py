"""Platform execution failures must survive collection without settling intents."""

import json
import socket
import tempfile
import unittest
from contextlib import redirect_stdout
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch

from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError, PlatformSimulationError
from alpha_research.integrations.brain.gateway import Gateway, GatewayError
from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.integrations.brain.runtime.collector import SimulationCollector
from alpha_research.integrations.brain.runtime.jobs import SimulationJobs
from alpha_research.integrations.brain.runtime.task import BrainTaskRuntime
from alpha_research.integrations.brain.runtime.transport import BrainTransport
from alpha_research.integrations.brain.service import RuntimeTransportServer
from alpha_research.state.store import atomic_write_json, read_json, file_sha256
from tests import test_independent_runtime as fixtures
from tests.test_independent_runtime import Response, FakeClient


class SimulationFailureDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = {key: self.root / filename for key, filename in {
            "output": "batch.json", "progress": "batch.progress.json",
        }.items()}
        self.progress = {"status": "SUBMITTED", "resume_url": "/simulations/P",
                         "request_sha256": "request", "receipt_sha256": "receipt"}
        atomic_write_json(self.paths["progress"], self.progress)
        self.request = {"case_key": "case", "run_id": "run", "batch_id": "batch",
                        "label": "production", "variants": [{}, {}]}
        self.responses = {
            "/simulations/P": {"status": "ERROR", "children": ["C1", "C2"]},
            "/simulations/C1": {"id": "C1", "status": "ERROR",
                                "message": "Your simulation probably took too much resource."},
            "/simulations/C2": {"id": "C2", "status": "ERROR",
                                "message": "Your simulation probably took too much resource."},
        }
        self.calls = []
        client = Mock()
        def request(method, path, **kwargs):
            self.calls.append((method, path))
            self.assertEqual(method, "GET")
            response = self.responses[path]
            if isinstance(response, Exception):
                raise response
            return Response(response)
        client.request.side_effect = request
        self.collector = SimulationCollector(
            transport=BrainTransport(client, retry_delays=()), workspace=Mock(),
            tags=Mock(), history=Mock(), poll_timeout=1,
        )

    def collect(self):
        with ThreadPoolExecutor(max_workers=1) as executor:
            jobs = SimulationJobs(executor, 1)
            handle = jobs.enqueue(self.collector, self.request, self.paths, self.progress)
            return jobs.collect({"job_ids": [handle["job_id"]], "wait_seconds": 2})

    def failure(self):
        progress = read_json(self.paths["progress"])
        self.assertEqual(progress["status"], "SUBMITTED")
        self.assertFalse(self.paths["output"].exists())
        self.collector.history.record_completed.assert_not_called()
        self.collector.tags.apply_completed.assert_not_called()
        return read_json(Path(progress["last_failure"]["evidence_ref"]))

    def test_resource_failure_reads_children_and_persists_original_evidence(self):
        receipt = self.collect()
        self.assertEqual(receipt["status"], "UNRESOLVED")
        self.assertEqual(receipt.get("error_code"), "SIMULATION_RESOURCE_LIMIT")
        failure = self.failure()
        self.assertEqual(failure["request_sha256"], "request")
        self.assertEqual(failure["response"], self.responses["/simulations/P"])
        self.assertEqual([row["response"]["message"] for row in failure["children"]],
                         [self.responses["/simulations/C1"]["message"]] * 2)
        self.assertEqual(self.calls, [("GET", "/simulations/" + value)
                                     for value in ("P", "C1", "C2")])

    def test_remote_error_text_is_saved_but_not_transmitted_as_ui_message(self):
        self.request["variants"] = [{}]
        self.responses["/simulations/P"] = {
            "status": "ERROR", "message": "private-provider-body-token=secret"}
        receipt = self.collect()
        self.assertEqual(receipt.get("error_code"), "SIMULATION_PLATFORM_FAILED")
        self.assertNotIn("private-provider", str(receipt))
        self.assertEqual(self.failure()["response"], self.responses["/simulations/P"])

    def test_unreadable_child_does_not_erase_known_parent_failure(self):
        self.responses["/simulations/C1"] = PlatformNetworkError("NETWORK_READ_UNAVAILABLE")
        self.responses["/simulations/C2"] = {"id": "C2", "status": "RUNNING"}
        receipt = self.collect()
        self.assertEqual(receipt.get("error_code"), "SIMULATION_PLATFORM_FAILED")
        failure = self.failure()
        self.assertEqual(failure["children"][0]["read_error"], "NETWORK_READ_UNAVAILABLE")
        self.assertEqual(failure["children"][1]["response"]["status"], "RUNNING")

    def test_child_failure_collects_siblings_when_parent_has_completed(self):
        self.responses["/simulations/P"]["status"] = "COMPLETE"
        self.responses["/simulations/C2"] = {"id": "C2", "status": "CANCELLED"}
        receipt = self.collect()
        self.assertEqual(receipt["status"], "UNRESOLVED")
        failure = self.failure()
        self.assertEqual(failure["failed_location"], "/simulations/C1")
        self.assertEqual(failure["parent_response"], self.responses["/simulations/P"])
        self.assertEqual([row["response"]["status"] for row in failure["children"]], ["ERROR", "CANCELLED"])

    def test_interrupted_child_diagnostic_publish_preserves_prior_referenced_evidence(self):
        writes = 0
        def save(path, value):
            nonlocal writes
            if path == self.paths["progress"]:
                writes += 1
                if writes == 2:
                    raise OSError("interrupted progress publication")
            atomic_write_json(path, value)
        with patch("alpha_research.integrations.brain.runtime.simulation_failures.atomic_write_json", side_effect=save):
            receipt = self.collect()
        self.assertEqual(receipt["status"], "UNRESOLVED")
        failure = read_json(self.paths["progress"])["last_failure"]
        self.assertEqual(file_sha256(Path(failure["evidence_ref"])), failure["evidence_sha256"])
        self.assertEqual(self.failure()["children"], [])

    def test_invalid_child_locations_are_never_requested(self):
        self.responses["/simulations/P"]["children"] = ["https://other.invalid/secret", "C2"]
        receipt = self.collect()
        self.assertEqual(receipt.get("error_code"), "SIMULATION_RESOURCE_LIMIT")
        self.assertEqual(self.failure()["children"][0]["read_error"], "INVALID_SIMULATION_LOCATION")
        self.assertEqual(self.calls, [("GET", "/simulations/P"), ("GET", "/simulations/C2")])

    def test_driver_and_gateway_keep_only_safe_failure_code(self):
        from alpha_research.application import brain_driver
        failure = PlatformSimulationError("/simulations/P", {
            "status": "ERROR", "message": "private-provider-body"})
        resources = Mock()
        resources.runtime.dispatch.side_effect = failure
        output = StringIO()
        with patch.object(brain_driver, "build_platform_query", return_value=resources), \
                patch("sys.argv", ["brain_driver"]), \
                patch("sys.stdin", StringIO('{"cmd":"resume_simulation_batch"}\n')), \
                redirect_stdout(output):
            self.assertEqual(brain_driver.main(), 0)
        receipt = json.loads(output.getvalue().splitlines()[-1])
        self.assertEqual(receipt["error_code"], "SIMULATION_PLATFORM_FAILED")
        gateway = Gateway()
        gateway.proc = Mock()
        gateway.proc.poll.return_value = None
        gateway._send = lambda _: receipt
        with self.assertRaises(GatewayError) as caught:
            gateway.call("resume_simulation_batch", batch_id="batch")
        self.assertEqual(caught.exception.code, "SIMULATION_PLATFORM_FAILED")
        self.assertIn("失败状态", str(caught.exception))
        self.assertNotIn("private-provider", output.getvalue() + str(caught.exception))

    def test_shared_service_preserves_safe_terminal_failure_code(self):
        account = BrainAccountRuntime(self.root / "state", client=FakeClient(),
                                      snapshot_root=self.root / "knowledge")
        self.addCleanup(account.close)
        task_id = "a" * 32
        account.allocator.acquire(task_id, 1, timeout=0)
        admission = Mock()
        admission.workspace.return_value = self.root / "task"
        failure = PlatformSimulationError("/simulations/P", {
            "status": "ERROR", "message": "private-provider-body"})
        with RuntimeTransportServer(account, "fixture-token", task_admission=admission) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with socket.create_connection(server.server_address, timeout=5) as connection, \
                        connection.makefile("rwb") as stream:
                    stream.write((json.dumps({"token": "fixture-token", "runtime_id": account.runtime_id,
                        "mode": "regular", "task_id": task_id, "launch_id": "b" * 32, "slots": 1}) + "\n").encode())
                    stream.flush()
                    self.assertTrue(json.loads(stream.readline())["ok"])
                    with patch.object(BrainTaskRuntime, "dispatch", side_effect=failure):
                        stream.write(b'{"cmd":"resume_simulation_batch"}\n')
                        stream.flush()
                        receipt = json.loads(stream.readline())
                    self.assertEqual(receipt["error_code"], "SIMULATION_PLATFORM_FAILED")
                    self.assertNotIn("private-provider", str(receipt))
            finally:
                server.shutdown()
                worker.join(timeout=5)


class SimulationFailureResumeTests(unittest.TestCase):
    _set_case_pnl = fixtures.TestIndependentRuntime._set_case_pnl
    _admit = fixtures.TestIndependentRuntime._admit
    _request = fixtures.TestIndependentRuntime._request

    def setUp(self):
        fixtures.TestIndependentRuntime.setUp(self)
        self._admit()

    def test_terminal_failure_resume_releases_capacity_without_success_or_repost(self):
        original = self.client.request
        def request(method, path, **kwargs):
            if method == "GET" and path == "/simulations/S1":
                self.client.calls.append((method, path, None, None))
                return Response({"status": "ERROR", "message": "Your simulation probably took too much resource."})
            return original(method, path, **kwargs)
        with patch.object(self.client, "request", side_effect=request):
            with self.assertRaises(PlatformSimulationError):
                self.runtime.services.submission.regular(self._request())
            handle = self.runtime.dispatch("enqueue_simulation_resume", self.runner)
            receipt = self.runtime.dispatch("collect_simulation_job", {
                "job_ids": [handle["job_id"]], "wait_seconds": 2})
        self.assertEqual(receipt["error_code"], "SIMULATION_RESOURCE_LIMIT")
        self.assertEqual(sum(call[0] == "POST" for call in self.client.calls), 1)
        self.assertEqual(len(list(self.runtime.account.ledger.pending(
            self.runtime.account.identity.namespace()))), 0)
        paths = self.runtime.services.workspace.batch_paths(self.runner["batch_id"], "production")
        self.assertEqual(read_json(paths["progress"])["status"], "SUBMITTED")
        self.assertEqual(len(list(paths["output"].parent.glob("*.failure.*.json"))), 2)
        self.assertFalse(paths["output"].exists())
        marker = read_json(paths["post_started"])
        with self.assertRaisesRegex(PlatformError, "pending recovery"):
            self.runtime.services.submission.history.assert_no_pending(
                set(marker["submission_keys"]), self.runtime.account.identity.namespace())
        self.assertEqual(self.runtime.services.submission.history.assert_no_pending(
            {"b" * 64}, self.runtime.account.identity.namespace()), 0)


if __name__ == "__main__":
    unittest.main()
