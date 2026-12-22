"""Bounded per-admitted-connection runtime measurements.

Observations never affect request admission, retry, evidence or slot release.
Only fixed route categories, numeric counts and durations are retained.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from urllib.parse import urlsplit
import time
import math


_current = ContextVar("brain_runtime_observations", default=None)
_KINDS = frozenset({"http_request", "transport_attempt", "transport_operation",
                    "retry_wait", "session_lock_wait", "catalog_lookup",
                    "catalog_case_hit", "catalog_task_hit", "catalog_shared_hit",
                    "catalog_platform_fetch"})
_METHODS = frozenset({"GET", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "HEAD"})
_ENDPOINTS = frozenset({"UNKNOWN", "OTHER", "SIMULATION_STATUS", "SIMULATIONS",
    "ALPHA_RECORDSET", "ALPHA_CORRELATION", "ALPHA_SUBRESOURCE", "ALPHA_DETAILS",
    "USER_ALPHAS", "DATA_FIELDS", "DATASETS", "OPERATORS", "THEMES", "AUTHENTICATION"})


def endpoint_kind(path):
    if not isinstance(path, str):
        return "UNKNOWN"
    try:
        parts = urlsplit(path).path.strip("/").split("/")
    except ValueError:
        return "UNKNOWN"
    root = parts[0]
    if root == "simulations":
        return "SIMULATION_STATUS" if len(parts) > 1 else "SIMULATIONS"
    if root == "alphas" and len(parts) > 1:
        if len(parts) > 2:
            if parts[2] == "recordsets":
                return "ALPHA_RECORDSET"
            if parts[2] == "correlations":
                return "ALPHA_CORRELATION"
            return "ALPHA_SUBRESOURCE"
        return "ALPHA_DETAILS"
    if parts[:3] == ["users", "self", "alphas"]:
        return "USER_ALPHAS"
    return {"data-fields": "DATA_FIELDS", "data-sets": "DATASETS", "themes": "THEMES",
            "operators": "OPERATORS", "authentication": "AUTHENTICATION"}.get(root, "OTHER")


class RuntimeObservations:
    def __init__(self):
        self._lock = Lock()
        self._rows = {}

    def record(self, kind, method, endpoint, elapsed_ms, *, status=None, failed=False):
        if (kind not in _KINDS or method not in _METHODS | {"OTHER"}
                or endpoint not in _ENDPOINTS or type(elapsed_ms) not in (int, float)
                or not 0 <= elapsed_ms < 10**18 or not math.isfinite(elapsed_ms)):
            return
        with self._lock:
            row = self._rows.setdefault((kind, method, endpoint),
                {"count": 0, "total_ms": 0.0, "max_ms": 0.0,
                 "http_429": 0, "errors": 0})
            row["count"] += 1
            row["total_ms"] += elapsed_ms
            row["max_ms"] = max(row["max_ms"], elapsed_ms)
            row["http_429"] += int(type(status) is int and status == 429)
            row["errors"] += int(bool(failed))

    def snapshot(self):
        with self._lock:
            return [{"kind": kind, "method": method, "endpoint": endpoint,
                     **row, "total_ms": round(row["total_ms"], 3),
                     "max_ms": round(row["max_ms"], 3)}
                    for (kind, method, endpoint), row in sorted(self._rows.items())]


@contextmanager
def observation_scope(observations):
    token = _current.set(observations)
    try:
        yield
    finally:
        _current.reset(token)


def bind_observations(callback):
    """Transfer only the metric owner, not arbitrary execution context."""
    owner = _current.get()
    def invoke(*args, **kwargs):
        with observation_scope(owner):
            return callback(*args, **kwargs)
    return invoke


def record_observation(kind, method, path, elapsed_ms, *, status=None, failed=False):
    owner = _current.get()
    if owner is not None:
        owner.record(kind, method if isinstance(method, str) and method in _METHODS else "OTHER",
                     endpoint_kind(path), elapsed_ms, status=status, failed=failed)


def observe_request(kind, method, path, call, *args, **kwargs):
    """Preserve the exact original call, even on exception; no auto-replay."""
    if _current.get() is None:
        return call(*args, **kwargs)
    started = time.monotonic()
    response = None
    failed = True
    try:
        response = call(*args, **kwargs)
        failed = False
        return response
    finally:
        record_observation(kind, method, path, (time.monotonic() - started) * 1000,
                           status=getattr(response, "status_code", None), failed=failed)
