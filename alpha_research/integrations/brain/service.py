"""Long-lived local BRAIN session service.

One service owns authentication and HTTP transport. Each connection has its
own PlatformRuntime context; remote simulation capacity is fenced by the
existing durable POST ledger and SubmissionGate.
"""
import argparse
import hmac
import json
import os
from pathlib import Path
import secrets
import socketserver
from threading import BoundedSemaphore, Lock, Thread, Event
from contextlib import contextmanager
import socket
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from alpha_research.integrations.brain.runtime import PlatformRuntime, ManualCatalogRequired
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.gateway import WHITELIST
from alpha_research.integrations.brain.guarded_protocol import (
    GUARDED_ORCHESTRATION_READS, READONLY_PROBE_COMMANDS, guarded_request_allowed,
)
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.state.task_workspace import task_workspace, task_stop_flag
from alpha_research.state.operation_lock import SubmissionGate
from alpha_research.integrations.brain.scheduler import SlotAllocator, SlotAdmissionError

MAX_FRAME = 16 * 1024 * 1024


class SharedClient:
    """Borrowed client: closing a research context never closes the service."""
    def __init__(self, client):
        self._client = client

    @property
    def base_url(self):
        return self._client.base_url

    @property
    def catalog_account(self):
        return self._client.catalog_account

    def request(self, *args, **kwargs):
        return self._client.request(*args, **kwargs)

    def close(self):
        pass


class BrainRuntimeService(socketserver.ThreadingTCPServer):
    daemon_threads = False
    block_on_close = True

    def __init__(self, state_root, client, token):
        self.state_root = Path(state_root).resolve()
        self.client = client
        self.token = token
        self.runtime_id = uuid4().hex
        self.closing = Event()
        self.connections = BoundedSemaphore(32)
        self.allocator = SlotAllocator(8)
        self._clients = set()
        self._task_connections = set()
        self._retired_tasks = set()
        self._clients_lock = Lock()
        self._closing = False
        # Initialize the namespace before serving concurrent readers.
        namespace = PlatformRuntime(self.state_root, client=SharedClient(client))
        namespace._owns_client = False
        namespace._account_namespace()
        self.executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="brain-global")
        super().__init__(("127.0.0.1", 0), ResearchConnection)

    def claim_connection(self, task_id):
        with self._clients_lock:
            if (task_id in self._task_connections or task_id in self._retired_tasks
                    or self._closing or task_id not in self.allocator.snapshot()["allocations"]):
                raise ValueError("duplicate or closing task connection")
            self._task_connections.add(task_id)

    def release_connection(self, task_id):
        with self._clients_lock:
            self._task_connections.discard(task_id)
            if task_id in self._retired_tasks:
                self._retired_tasks.discard(task_id)
                self.allocator.release(task_id)

    def retire_task(self, task_id):
        """Release only after the child and its Runtime polling have drained."""
        with self._clients_lock:
            if task_id in self._task_connections:
                self._retired_tasks.add(task_id)
            else:
                self.allocator.release(task_id)

    def capacity_snapshot(self):
        runtime = PlatformRuntime(self.state_root, client=SharedClient(self.client))
        runtime._owns_client = False
        account = runtime._account_namespace()
        by_task = {}
        pending = 0
        for marker, _ in runtime._pending_post_markers(account):
            pending += 1
            relative = marker.relative_to(self.state_root)
            if relative.parts[0] == "research_tasks":
                task = relative.parts[1]
                by_task[task] = by_task.get(task, 0) + 1
        return {"limit": 8, "pending": pending, "available": max(0, 8 - pending), "by_task": by_task}

    def begin_shutdown(self):
        # Serialize the shutdown fence against the start of a platform POST.
        with SubmissionGate(self.state_root):
            self.closing.set()
        self.allocator.close()

    def server_close(self):
        if not self.closing.is_set():
            self.begin_shutdown()
        with self._clients_lock:
            self._closing = True
            for request in self._clients:
                try:
                    request.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        super().server_close()
        self.executor.shutdown(wait=True)

    def process_request(self, request, client_address):
        if not self.connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        with self._clients_lock:
            if self._closing:
                self.connections.release()
                self.shutdown_request(request)
                return
            self._clients.add(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self._clients_lock:
                self._clients.discard(request)
            self.connections.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._clients_lock:
                self._clients.discard(request)
            self.connections.release()


class ResearchConnection(socketserver.StreamRequestHandler):
    def read_frame(self):
        raw = self.rfile.readline(MAX_FRAME + 1)
        if not raw:
            return None
        if len(raw) > MAX_FRAME or not raw.endswith(b"\n"):
            raise ValueError("invalid frame size")
        frame = json.loads(raw)
        if not isinstance(frame, dict):
            raise ValueError("invalid frame")
        return frame

    def send_frame(self, value):
        self.wfile.write(json.dumps(value, ensure_ascii=True, default=str).encode() + b"\n")
        self.wfile.flush()

    def handle(self):
        runtime = None
        allocation = None
        try:
            self.request.settimeout(10)
            hello = self.read_frame()
            if (not hello or not isinstance(hello.get("token"), str)
                    or not hmac.compare_digest(hello["token"], self.server.token)
                    or hello.get("runtime_id") != self.server.runtime_id
                    or self.server.closing.is_set()
                    or hello.get("mode") not in {"regular", "read_only", "guarded"}):
                return
            mode = hello["mode"]
            task_id = hello.get("task_id")
            slots = hello.get("slots", 1)
            if task_id is not None:
                workspace = task_workspace(self.server.state_root.parent, task_id)
                manifest_path = workspace.parent / "task.json"
                if manifest_path.is_symlink():
                    raise ValueError("task manifest symlink forbidden")
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if (manifest.get("task_id") != task_id or manifest.get("slots") != slots
                        or manifest.get("runtime_id") != self.server.runtime_id
                        or not isinstance(hello.get("launch_id"), str)
                        or manifest.get("launch_id") != hello["launch_id"]
                        or manifest.get("status") not in {"running", "recovering"}):
                    raise ValueError("task not admitted")
                state = workspace / "state"
            else:
                state = self.server.state_root
            runtime = PlatformRuntime(state, client=SharedClient(self.server.client))
            runtime._shared_state = self.server.state_root
            runtime.manual_catalog_only = task_id is not None
            runtime._stop_signals.global_flag = self.server.state_root / "stop.flag"
            runtime._stop_signals.launch_flag = (task_stop_flag(self.server.state_root.parent, task_id)
                                                   if task_id else None)
            runtime._stop_signals.extra_stop = self.server.closing.is_set
            if mode == "regular":
                if task_id is None:
                    raise ValueError("mutating connection requires isolated task")
                if self.server.allocator.snapshot()["allocations"].get(task_id) != slots:
                    raise ValueError("task has no active slot reservation")
                runtime._slot_allocation = slots
                self.server.claim_connection(task_id)
                allocation = task_id
            runtime._simulation_executor = self.server.executor
            runtime._owns_executor = False
            self.request.settimeout(None)
            self.send_frame({"ok": True, "stage": "ready", "connection_id": uuid4().hex})
            while True:
                frame = self.read_frame()
                if frame is None or frame.get("cmd") == "shutdown":
                    break
                command = frame.get("cmd")
                params = {k: v for k, v in frame.items() if k != "cmd"}
                try:
                    if self.server.closing.is_set():
                        raise ValueError("shared runtime is shutting down")
                    if command not in WHITELIST:
                        raise ValueError("command forbidden")
                    if mode == "read_only" and command not in READONLY_PROBE_COMMANDS:
                        raise ValueError("read-only command forbidden")
                    if mode == "guarded" and (command not in GUARDED_ORCHESTRATION_READS
                                              or not guarded_request_allowed(command, params)):
                        raise ValueError("guarded command forbidden")
                    if command == "simulation_slots":
                        result = {**runtime.simulation_slots(),
                                  "scheduler": self.server.allocator.snapshot()}
                    elif command in {"simulate_batch", "simulate_canary_once", "simulate_super",
                                     "resume_simulation_batch"}:
                        if any(not job.done() for job in runtime._simulation_jobs.values()):
                            raise ValueError("collect outstanding jobs before synchronous simulation")
                        result = self.server.executor.submit(runtime.dispatch, command, params).result()
                    else:
                        result = runtime.dispatch(command, params)
                    response = {"ok": True, "result": result}
                except ManualCatalogRequired:
                    response = {"ok": False, "error": "manual catalog pull required",
                                "error_code": "CATALOG_MANUAL_PULL_REQUIRED"}
                except Exception:
                    response = {"ok": False, "error": "shared runtime operation failed"}
                self.send_frame(response)
        except (OSError, ValueError, SlotAdmissionError):
            pass
        finally:
            try:
                if runtime is not None:
                    runtime.close()
            finally:
                if allocation is not None:
                    self.server.release_connection(allocation)


@contextmanager
def running_service(root):
    """Own one session and endpoint for the entire workspace lifetime."""
    state = Path(root).resolve() / "state"
    state.mkdir(parents=True, exist_ok=True)
    endpoint = state / "brain-runtime.json"
    if state.is_symlink() or endpoint.is_symlink():
        raise ValueError("runtime endpoint symlink forbidden")
    with SingleWriterLock(state / "brain-runtime.lock"), SingleWriterLock(state / "agent.lock"):
        client = BrainHttpClient()
        try:
            client.catalog_account
            token = secrets.token_urlsafe(48)
            with BrainRuntimeService(state, client, token) as server:
                temporary = state / ("brain-runtime-" + uuid4().hex + ".tmp")
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        json.dump({"port": server.server_address[1], "token": token,
                                   "pid": os.getpid(), "protocol": 2,
                                   "runtime_id": server.runtime_id}, stream)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temporary, endpoint)
                    thread = Thread(target=server.serve_forever, name="brain-runtime", daemon=True)
                    thread.start()
                    try:
                        yield server
                    finally:
                        server.begin_shutdown()
                        server.shutdown()
                        thread.join()
                        endpoint.unlink(missing_ok=True)
                finally:
                    temporary.unlink(missing_ok=True)
        finally:
            client.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", required=True, type=Path)
    args = parser.parse_args()
    from threading import Event
    with running_service(args.state_root):
        try:
            Event().wait()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
