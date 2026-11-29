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
from threading import BoundedSemaphore
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from alpha_research.integrations.brain.runtime import PlatformRuntime, WorldQuantClient
from alpha_research.integrations.brain.gateway import WHITELIST
from alpha_research.integrations.brain.guarded_protocol import (
    GUARDED_ORCHESTRATION_READS, READONLY_PROBE_COMMANDS, guarded_request_allowed,
)
from alpha_research.state.writer_lock import SingleWriterLock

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
        self.connections = BoundedSemaphore(32)
        self.executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="brain-global")
        super().__init__(("127.0.0.1", 0), ResearchConnection)

    def server_close(self):
        super().server_close()
        self.executor.shutdown(wait=True)

    def process_request(self, request, client_address):
        if not self.connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.connections.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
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
        try:
            self.request.settimeout(10)
            hello = self.read_frame()
            if (not hello or not isinstance(hello.get("token"), str)
                    or not hmac.compare_digest(hello["token"], self.server.token)
                    or hello.get("mode") not in {"regular", "read_only", "guarded"}):
                return
            mode = hello["mode"]
            runtime = PlatformRuntime(self.server.state_root, client=SharedClient(self.server.client))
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
                    if command not in WHITELIST:
                        raise ValueError("command forbidden")
                    if mode == "read_only" and command not in READONLY_PROBE_COMMANDS:
                        raise ValueError("read-only command forbidden")
                    if mode == "guarded" and (command not in GUARDED_ORCHESTRATION_READS
                                              or not guarded_request_allowed(command, params)):
                        raise ValueError("guarded command forbidden")
                    result = runtime.dispatch(command, params)
                    response = {"ok": True, "result": result}
                except Exception:
                    response = {"ok": False, "error": "shared runtime operation failed"}
                self.send_frame(response)
        except (OSError, ValueError):
            pass
        finally:
            if runtime is not None:
                runtime.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", required=True, type=Path)
    args = parser.parse_args()
    state = args.state_root.resolve() / "state"
    state.mkdir(parents=True, exist_ok=True)
    endpoint = state / "brain-runtime.json"
    with SingleWriterLock(state / "brain-runtime.lock"):
        client = WorldQuantClient()
        # Validate credential source and pin account before exposing service.
        client.catalog_account
        token = secrets.token_urlsafe(48)
        try:
            with BrainRuntimeService(state, client, token) as server:
                temporary = state / ("brain-runtime-" + uuid4().hex + ".tmp")
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump({"port": server.server_address[1], "token": token,
                               "pid": os.getpid()}, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, endpoint)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    endpoint.unlink(missing_ok=True)
        finally:
            client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
