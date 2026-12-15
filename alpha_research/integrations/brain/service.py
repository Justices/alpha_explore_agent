"""Long-lived local BRAIN session service.

The account runtime owns authentication and HTTP transport. Each connection has an
immutable task binding; remote simulation capacity is fenced by the
existing durable POST ledger and SubmissionGate.
"""

import hmac
import json
import os
from pathlib import Path
import secrets
import socketserver
from threading import BoundedSemaphore, Lock, Thread
from contextlib import contextmanager
import socket
from uuid import uuid4

from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.integrations.brain.runtime.bindings import TaskCapacityBinding
from alpha_research.integrations.brain.common import (
    ManualCatalogRequired,
    PlatformError,
    PlatformNetworkError,
    PlatformSimulationError,
)
from alpha_research.state.store import StopSignals
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.gateway import WHITELIST
from alpha_research.integrations.brain.runtime.qualification_jobs import QUALIFICATION_JOB_COMMANDS
from alpha_research.integrations.brain.catalog_error_codes import (
    CATALOG_COMMANDS, classify_catalog_failure, catalog_failure_stage,
    catalog_exception_kind, safe_catalog_error_source,
)
from alpha_research.integrations.brain.guarded_protocol import (
    GUARDED_ORCHESTRATION_READS,
    READONLY_PROBE_COMMANDS,
    guarded_request_allowed,
)
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.state.task_workspace import task_stop_flag
from alpha_research.state.capacity import SlotAdmissionError

MAX_FRAME = 16 * 1024 * 1024


class RuntimeTransportServer(socketserver.ThreadingTCPServer):
    daemon_threads = False
    block_on_close = True

    def __init__(self, account, token, *, task_admission=None):
        self.account = account
        self.task_admission = task_admission
        self.runtime_id = account.runtime_id
        self.is_account_closing = account.is_closing
        self.scheduler_snapshot = account.allocation_snapshot
        self.submit_background = account.submit_background
        self.open_task = account.open_task
        self.state_root = account.state_root
        self.token = token
        self.connections = BoundedSemaphore(32)
        self._clients = set()
        self._clients_lock = Lock()
        self._closing = False
        self.task_control = None
        super().__init__(("127.0.0.1", 0), ResearchConnection)

    def attach_task_control(self, control):
        with self._clients_lock:
            if self._closing or self.task_control is not None:
                raise RuntimeError("runtime already owns a task control endpoint")
            self.task_control = control

    def server_close(self):
        if not self.is_account_closing():
            self.account.begin_shutdown()
        with self._clients_lock:
            self._closing = True
            for request in self._clients:
                try:
                    request.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        super().server_close()
        self.account.close()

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
        self.wfile.write(
            json.dumps(value, ensure_ascii=True, default=str).encode() + b"\n"
        )
        self.wfile.flush()

    def handle(self):
        runtime = None
        try:
            self.request.settimeout(10)
            hello = self.read_frame()
            if (
                not hello
                or not isinstance(hello.get("token"), str)
                or not hmac.compare_digest(hello["token"], self.server.token)
                or hello.get("runtime_id") != self.server.runtime_id
                or self.server.is_account_closing()
                or hello.get("mode") not in {"regular", "read_only", "guarded", "tasks"}
            ):
                return
            mode = hello["mode"]
            if mode == "tasks":
                if hello.get("request") == {"operation": "health"}:
                    self.send_frame(
                        {
                            "ok": True,
                            "result": {
                                "runtime_id": self.server.runtime_id,
                                "task_control_ready": self.server.task_control
                                is not None,
                            },
                        }
                    )
                    return
                if self.server.task_control is None:
                    self.send_frame(
                        {"ok": False, "error": "task supervisor unavailable"}
                    )
                    return
                try:
                    result = self.server.task_control.handle(hello.get("request"))
                    self.send_frame({"ok": True, "result": result})
                except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                    self.send_frame({"ok": False, "error": "task admission failed"})
                return
            task_id = hello.get("task_id")
            slots = hello.get("slots", 1)
            if task_id is not None:
                if self.server.task_admission is None:
                    raise ValueError("task admission unavailable")
                workspace = self.server.task_admission.workspace(
                    task_id, slots=slots, launch_id=hello.get("launch_id"),
                    runtime_id=self.server.runtime_id,
                )
                state = workspace / "state"
            else:
                state = self.server.state_root
            if mode == "regular" and (task_id is None or type(slots) is not int or slots < 1):
                raise ValueError("mutating connection requires positive admitted Simulation capacity")
            stop_signals = StopSignals(state)
            stop_signals.global_flag = self.server.state_root / "stop.flag"
            stop_signals.launch_flag = (
                task_stop_flag(self.server.state_root.parent, task_id)
                if task_id
                else None
            )
            stop_signals.extra_stop = self.server.is_account_closing
            binding = TaskCapacityBinding(
                state,
                self.server.state_root,
                slots if mode == "regular" else 0,
                task_id,
                hello.get("launch_id"),
                self.server.runtime_id,
            )
            runtime = self.server.open_task(binding, stop_signals=stop_signals)
            self.request.settimeout(None)
            self.send_frame(
                {"ok": True, "stage": "ready", "connection_id": uuid4().hex,
                 **({"qualification_read_jobs_v1": True}
                    if mode == "regular" and binding.slots else {})}
            )
            while True:
                frame = self.read_frame()
                if frame is None or frame.get("cmd") == "shutdown":
                    break
                command = frame.get("cmd")
                params = {k: v for k, v in frame.items() if k != "cmd"}
                try:
                    if self.server.is_account_closing():
                        raise ValueError("shared runtime is shutting down")
                    if (command not in WHITELIST
                            and not (mode == "regular" and binding.slots
                                     and command in QUALIFICATION_JOB_COMMANDS)):
                        raise ValueError("command forbidden")
                    if mode == "read_only" and command not in READONLY_PROBE_COMMANDS:
                        raise ValueError("read-only command forbidden")
                    if mode == "guarded" and (
                        command not in GUARDED_ORCHESTRATION_READS
                        or not guarded_request_allowed(command, params)
                    ):
                        raise ValueError("guarded command forbidden")
                    if command == "simulation_slots":
                        result = {
                            **runtime.capacity.snapshot(),
                            "scheduler": self.server.scheduler_snapshot(),
                        }
                    elif command in {
                        "simulate_batch",
                        "simulate_canary_once",
                        "simulate_super",
                        "resume_simulation_batch",
                    }:
                        if runtime.jobs.active_count:
                            raise ValueError(
                                "collect outstanding jobs before synchronous simulation"
                            )
                        result = self.server.submit_background(
                            runtime.dispatch, command, params
                        ).result()
                    else:
                        result = runtime.dispatch(command, params)
                    response = {"ok": True, "result": result}
                except ManualCatalogRequired:
                    response = {
                        "ok": False,
                        "error": "manual catalog pull required",
                        "error_code": "CATALOG_MANUAL_PULL_REQUIRED",
                    }
                except PlatformNetworkError as exc:
                    response = {"ok": False, "error": "platform network operation pending", "error_code": exc.recovery_code}
                except PlatformSimulationError as exc:
                    response = {"ok": False, "error": "platform simulation failed", "error_code": exc.code}
                except Exception as exc:
                    response = {"ok": False, "error": "shared runtime operation failed"}
                    if command in CATALOG_COMMANDS:
                        response.update(
                            error="catalog preparation failed",
                            error_code=classify_catalog_failure(exc),
                            error_stage=catalog_failure_stage(exc),
                            error_kind=catalog_exception_kind(exc),
                            error_phase="PLATFORM_DISPATCH",
                            error_source=safe_catalog_error_source(exc),
                        )
                self.send_frame(response)
        except (OSError, ValueError, SlotAdmissionError, PlatformError):
            pass
        finally:
            if runtime is not None:
                runtime.close()


@contextmanager
def running_service(root, *, credentials=None, task_admission=None):
    """Own one session and endpoint for the entire workspace lifetime."""
    state = Path(root).resolve() / "state"
    state.mkdir(parents=True, exist_ok=True)
    endpoint = state / "brain-runtime.json"
    if state.is_symlink() or endpoint.is_symlink():
        raise ValueError("runtime endpoint symlink forbidden")
    with (
        SingleWriterLock(state / "brain-runtime.lock"),
        SingleWriterLock(state / "agent.lock"),
    ):
        client = BrainHttpClient(credentials=credentials)
        account = None
        try:
            client.catalog_account
            token = secrets.token_urlsafe(48)
            account = BrainAccountRuntime(state, client=client)
            account.identity.namespace()
            with RuntimeTransportServer(account, token, task_admission=task_admission) as server:
                temporary = state / ("brain-runtime-" + uuid4().hex + ".tmp")
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        json.dump(
                            {
                                "port": server.server_address[1],
                                "token": token,
                                "pid": os.getpid(),
                                "protocol": 2,
                                "runtime_id": server.runtime_id,
                            },
                            stream,
                        )
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temporary, endpoint)
                    thread = Thread(
                        target=server.serve_forever, name="brain-runtime", daemon=True
                    )
                    thread.start()
                    try:
                        yield server
                    finally:
                        server.account.begin_shutdown()
                        server.shutdown()
                        thread.join()
                        endpoint.unlink(missing_ok=True)
                finally:
                    temporary.unlink(missing_ok=True)
        finally:
            if account is not None:
                account.close()
            else:
                client.close()
