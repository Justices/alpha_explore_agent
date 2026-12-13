"""Offline wire-level tests of the admitted task's qualification I/O lane."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4
import socket

from alpha_research.integrations.brain.common import PlatformNetworkError
from alpha_research.integrations.brain.gateway import Gateway, GatewayError
from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.integrations.brain.runtime.qualification_jobs import (
    BEGIN_QUALIFICATION_READ, COLLECT_QUALIFICATION_READ,
)
from alpha_research.integrations.brain.service import RuntimeTransportServer
from alpha_research.qualification.gates import parse_correlations
from alpha_research.state.workspaces import WorkspaceBinding, WorkspaceRegistry
from tests.test_independent_runtime import FakeClient


class QualificationRPCTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.client = FakeClient()

        def pnl(values):
            return {"count": len(values), "next": None,
                    "schema": {"properties": [{"name": "date"}, {"name": "pnl"}]},
                    "records": [[f"2024-01-{i + 1:02d}", value]
                                for i, value in enumerate(values)]}

        self.client.pnl = {"A1": pnl([0, 1, 3, 6]), "B1": pnl([0, 1, 4, 5])}
        self.client.os_alphas = [
            {"id": "B1", "settings": {"region": "GLB"}, "classifications": []}
        ]
        self.account = BrainAccountRuntime(self.root / "state", client=self.client,
                                           snapshot_root=self.root / "knowledge")
        self.addCleanup(self.account.close)
        self.task_id = uuid4().hex
        self.launch_id = uuid4().hex
        binding = WorkspaceBinding(self.root, self.task_id)
        registry = WorkspaceRegistry(self.root)
        registry.bind(binding)
        (binding.root / "state").mkdir(parents=True)
        self.account.allocator.acquire(self.task_id, 2, timeout=0)
        admission = Mock()

        def admitted_workspace(task_id, *, slots, launch_id, runtime_id):
            # Only the supervisor boundary is synthetic. Exercise the real
            # workspace binding, task ID and account reservation contracts.
            if (task_id, slots, launch_id, runtime_id) != (
                    self.task_id, 2, self.launch_id, self.account.runtime_id):
                raise ValueError("fixture admission identity mismatch")
            return registry.load(task_id).root

        admission.workspace.side_effect = admitted_workspace
        self.token = "offline-fixture-" + "a" * 40
        self.server = RuntimeTransportServer(self.account, self.token,
                                             task_admission=admission)
        self.server_thread = Thread(target=lambda: self.server.serve_forever(poll_interval=0.05))
        self.server_thread.start()
        self.addCleanup(self.close_server)
        self.params = {"case_key": "case", "run_id": "run", "alpha_id": "A1"}

    def close_server(self):
        self.server.shutdown()
        self.server_thread.join(5)
        self.server.server_close()

    def connect(self, mode="regular"):
        gateway = Gateway(read_only=mode == "read_only",
                          orchestration_guarded=mode == "guarded", environ={})
        gateway._socket = socket.create_connection(self.server.server_address, timeout=5)
        gateway._stream = gateway._socket.makefile("rwb")
        self.addCleanup(gateway.shutdown)
        gateway.auth_info = gateway._send({
            "token": self.token, "mode": mode,
            "task_id": self.task_id if mode == "regular" else None,
            "slots": 2, "launch_id": self.launch_id if mode == "regular" else None,
            "runtime_id": self.account.runtime_id,
        })
        self.assertTrue(gateway.auth_info["ok"])
        if mode == "regular":
            runtime = self.task()
            self.assertEqual(runtime.binding.task_id, self.task_id)
            self.assertEqual(runtime.binding.launch_id, self.launch_id)
            self.assertEqual(runtime.binding.state_root,
                             WorkspaceRegistry(self.root).load(self.task_id).root / "state")
            self.assertEqual(runtime.binding.slots, 2)
        return gateway

    def task(self):
        return next(session for session in self.account._sessions.values()
                    if session.binding.task_id == self.task_id)

    def test_slow_correlation_does_not_hold_simulation_rpc_or_change_capacity(self):
        gateway = self.connect()
        self.assertIs(gateway.auth_info["qualification_read_jobs_v1"], True)
        details = gateway.call("get_alpha_details", **self.params)
        gateway.set_audit_evidence(details, 0.7)
        local = gateway.call("check_local_self_correlation", **self.params,
                             self_corr_max=0.7, batch_id="batch_1")
        self.assertEqual(local["status"], "pass")
        gateway.set_audit_evidence(details, 0.7, local)
        # A settled synthetic simulation job on the same admitted connection.
        # No real submission is made, and no extra slot is acquired.
        runtime = self.task()
        settled = runtime.jobs.completed(
            {"case_key": "case", "run_id": "run", "batch_id": "done", "label": "production"},
            {"runner": {}, "results": [{"alpha_id": "B2"}]},
        )
        entered, release = Event(), Event()
        result, errors = [], []
        original = self.client.request

        def request(method, path, **kwargs):
            if path == "/alphas/A1/correlations/prod":
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("fixture read was not released")
            return original(method, path, **kwargs)

        def qualify():
            try:
                result.append(gateway.call(
                    "check_correlation", **self.params, self_corr_max=0.7,
                    batch_id="batch_1", contender_ids=["B1"]))
            except BaseException as exc:
                errors.append(exc)

        with patch.object(self.client, "request", side_effect=request):
            worker = Thread(target=qualify)
            worker.start()
            try:
                self.assertTrue(entered.wait(5), errors)
                # The worker is blocked on a real runtime read. The same
                # Gateway can still collect settled simulation evidence.
                capacity = gateway.call("simulation_slots")
                self.assertEqual(capacity["available"], 2)
                collected = gateway.call("collect_simulation_job",
                                         job_ids=[settled["job_id"]], wait_seconds=0)
                self.assertEqual(collected["status"], "COMPLETE")
                self.assertEqual(collected["result"]["results"], [{"alpha_id": "B2"}])
                self.assertTrue(worker.is_alive())
                # Even raw frames cannot race a second audit/read lane.
                self.assertFalse(gateway._send({"cmd": BEGIN_QUALIFICATION_READ,
                    "operation": "get_alpha_details", "params": self.params})["ok"])
                self.assertFalse(gateway._send({"cmd": "get_alpha_details", **self.params})["ok"])
                self.assertFalse(gateway._send({"cmd": COLLECT_QUALIFICATION_READ,
                    "job_id": "f" * 32})["ok"])
            finally:
                release.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(parse_correlations(result[0])["prod"], 0.4)
        self.assertEqual(parse_correlations(result[0])["self"], 0.5)
        self.assertEqual(runtime.jobs.active_count, 0)
        self.assertEqual(self.account.allocator.snapshot()["allocations"][self.task_id], 2)
        self.assertFalse(any(method == "POST" for method, *_ in self.client.calls))

    def test_network_failure_is_typed_consumed_and_never_automatically_replayed(self):
        gateway = self.connect()
        attempts = []
        original = self.client.request

        def request(method, path, **kwargs):
            if path == "/alphas/A1":
                attempts.append(path)
                if len(attempts) == 1:
                    raise PlatformNetworkError("NETWORK_READ_UNAVAILABLE")
            return original(method, path, **kwargs)

        with patch.object(self.client, "request", side_effect=request):
            with self.assertRaises(GatewayError) as caught:
                gateway.call("get_alpha_details", **self.params)
            self.assertEqual(caught.exception.code, "NETWORK_READ_UNAVAILABLE")
            self.assertEqual(len(attempts), 1)
            self.assertEqual(gateway.call("get_alpha_details", **self.params)["id"], "A1")
            self.assertEqual(len(attempts), 2)

    def test_no_admission_expansion_or_unbound_operation(self):
        gateway = self.connect()
        for operation, params in (
            ("simulate_batch", self.params),
            ("tag_alpha", self.params),
            ("submit_alpha", self.params),
            (BEGIN_QUALIFICATION_READ, self.params),
            ("get_alpha_details", {"alpha_id": "A1"}),
        ):
            with self.subTest(operation=operation, params=params):
                self.assertFalse(gateway._send({"cmd": BEGIN_QUALIFICATION_READ,
                    "operation": operation, "params": params})["ok"])
        # Gateway still checks the RA precondition before any correlation job.
        with self.assertRaises(GatewayError):
            gateway.call("check_correlation", **self.params, self_corr_max=0.7)
        self.assertEqual(self.client.calls, [])
        for mode in ("read_only", "guarded"):
            other = self.connect(mode)
            self.assertNotIn("qualification_read_jobs_v1", other.auth_info)
            self.assertFalse(other._send({"cmd": BEGIN_QUALIFICATION_READ,
                "operation": "get_alpha_details", "params": self.params})["ok"])
            other.shutdown()

    def test_runtime_observations_follow_bound_worker_and_close(self):
        gateway = self.connect()
        runtime = self.task()
        self.assertEqual(gateway.call("get_alpha_details", **self.params)["id"], "A1")
        active = self.account.runtime_observations(self.task_id, self.launch_id)
        self.assertEqual(active["state"], "active")
        self.assertEqual(active["scope"], "admitted_connection")
        self.assertEqual([(r["kind"], r["method"], r["endpoint"], r["count"])
                          for r in active["rows"]],
                         [("transport_attempt", "GET", "ALPHA_DETAILS", 1),
                          ("transport_operation", "GET", "ALPHA_DETAILS", 1)])
        self.assertIsNone(self.account.runtime_observations(self.task_id, "wrong"))
        closed = Event()
        original = runtime._on_close
        def retire():
            original()
            closed.set()
        with patch.object(runtime, "_on_close", side_effect=retire):
            gateway.shutdown()
            self.assertTrue(closed.wait(5))
        final = self.account.runtime_observations(self.task_id, self.launch_id)
        self.assertEqual(final["state"], "closed")
        self.assertEqual(final["rows"], active["rows"])
        final["rows"][0]["count"] = 999
        self.assertEqual(self.account.runtime_observations(
            self.task_id, self.launch_id)["rows"][0]["count"], 1)

    def test_old_runtime_capability_falls_back_to_original_direct_read(self):
        gateway = self.connect()
        gateway.auth_info.pop("qualification_read_jobs_v1")
        self.assertEqual(gateway.call("get_alpha_details", **self.params)["id"], "A1")
        self.assertIsNone(self.task().qualification_reads._executor)

    def test_disconnect_joins_read_worker_before_retiring_task_allocation(self):
        gateway = self.connect()
        runtime = self.task()
        entered, release, joining, retired = Event(), Event(), Event(), Event()
        original_request = self.client.request
        original_close = runtime.qualification_reads.close
        original_retire = runtime._on_close

        def request(method, path, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("fixture read was not released")
            return original_request(method, path, **kwargs)

        def close():
            joining.set()
            original_close()

        def retire():
            original_retire()
            retired.set()

        with (patch.object(self.client, "request", side_effect=request),
              patch.object(runtime.qualification_reads, "close", side_effect=close),
              patch.object(runtime, "_on_close", side_effect=retire)):
            try:
                started = gateway._send({"cmd": BEGIN_QUALIFICATION_READ,
                    "operation": "get_alpha_details", "params": self.params})
                self.assertTrue(started["ok"])
                self.assertTrue(entered.wait(5))
                gateway.shutdown()
                self.assertTrue(joining.wait(5))
                self.account.retire_task(self.task_id)
                self.assertIn(self.task_id, self.account.allocator.snapshot()["allocations"])
                self.assertFalse(retired.is_set())
            finally:
                release.set()
            self.assertTrue(retired.wait(5))
            self.assertNotIn(self.task_id, self.account.allocator.snapshot()["allocations"])
