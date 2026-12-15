"""Connect an independent CLI to the workspace's existing task supervisor."""

import json
from pathlib import Path
import socket


class TaskAdmissionClient:
    def __init__(self, endpoint):
        self.endpoint = Path(endpoint)

    def request(self, operation, *, response_timeout=10, **fields):
        if self.endpoint.is_symlink() or self.endpoint.parent.is_symlink():
            raise ValueError("runtime endpoint symlink forbidden")
        endpoint = json.loads(self.endpoint.read_text(encoding="utf-8"))
        if (
            endpoint.get("protocol") != 2
            or type(endpoint.get("port")) is not int
            or not 1 <= endpoint["port"] <= 65535
            or not isinstance(endpoint.get("token"), str)
        ):
            raise ValueError("invalid runtime admission endpoint")
        with socket.create_connection(
            ("127.0.0.1", endpoint["port"]), timeout=10
        ) as connection:
            connection.settimeout(response_timeout)
            with connection.makefile("rwb") as stream:
                payload = {
                    "token": endpoint["token"],
                    "mode": "tasks",
                    "runtime_id": endpoint["runtime_id"],
                    "request": {"operation": operation, **fields},
                }
                stream.write(json.dumps(payload, default=str).encode("utf-8") + b"\n")
                stream.flush()
                raw = stream.readline(8 * 1024 * 1024 + 1)
                if not raw:
                    raise ConnectionError(
                        "runtime connection closed before admission response"
                    )
                if not raw.endswith(b"\n") or len(raw) > 8 * 1024 * 1024:
                    raise ValueError("invalid admission response")
                response = json.loads(raw)
        if response.get("ok") is not True or not isinstance(
            response.get("result"), dict
        ):
            raise RuntimeError("shared task supervisor did not admit the request")
        return response["result"]
