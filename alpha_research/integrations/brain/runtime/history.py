"""SimulationHistory owns its injected platform capabilities."""

from datetime import datetime, timedelta, timezone
import re
from alpha_research.progress import write_progress
from alpha_research.simulation.cache import BacktestCacheError
from alpha_research.simulation.platform_cache import (
    cache_record,
    history_payload,
    submission_key,
)
from alpha_research.state.store import atomic_write_json, file_sha256
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.operation_lock import SubmissionGate
from alpha_research.integrations.brain.common import PlatformError, _component
from alpha_research.simulation.cache import BacktestCache
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.integrations.brain.runtime.evidence import read_platform_json


class SimulationHistory:
    ALPHA_HISTORY_CAP = 1000

    def __init__(self, *, transport, identity, ledger, shared_state):
        self.transport = transport
        self.identity = identity
        self.ledger = ledger
        self.shared_state = shared_state

    def payloads(self, request):
        settings = SimulationSettings.to_platform(request["settings"])
        if request.get("type") == "SUPER":
            return [
                {
                    "type": "SUPER",
                    "settings": settings,
                    "selection": row["selection"],
                    "combo": row["combo"],
                }
                for row in request["variants"]
            ]
        return [
            {"type": "REGULAR", "settings": settings, "regular": row["expression"]}
            for row in request["variants"]
        ]

    def assert_no_pending(self, submission_keys, account):
        """Check durable POST markers under the submission gate before starting new work."""
        pending = 0
        for marker_path, marker, settled in self.ledger.submissions(account):
            pending += not settled
            request_digest = marker.get("request_sha256")
            keys = marker.get("submission_keys")
            if (
                not isinstance(keys, list)
                or not keys
                or any(
                    not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{64}", key)
                    for key in keys
                )
            ):
                request_path = marker_path.with_suffix("").with_suffix(".request.json")
                if (
                    not LocalFileSystem.path(request_path).is_file()
                    or file_sha256(request_path) != request_digest
                ):
                    raise PlatformError(
                        "pending simulation request evidence is unreadable"
                    )
                previous = self.payloads(read_platform_json(request_path))
                keys = [submission_key(payload) for payload in previous]
            if submission_keys.intersection(keys):
                write_progress("同一回测请求已有待核对的提交记录，已跳过重复提交")
                raise PlatformError(
                    "identical simulation request is pending recovery; no simulation posted"
                )
        return pending

    def assert_uncached(self, payloads):
        try:
            cache = self.cache()
            records = [cache_record(payload) for payload in payloads]
            fingerprints = {cache.fingerprint(**record) for record in records}
            if len(fingerprints) != len(records):
                raise PlatformError("simulation request contains duplicate cache keys")
            if any(cache.find(**record) for record in records):
                raise PlatformError(
                    "platform backtest cache possible hit; no simulation posted"
                )
        except BacktestCacheError as exc:
            raise PlatformError("platform backtest cache is unavailable") from exc

    def record_completed(self, request):
        try:
            with SubmissionGate(self.shared_state):
                cache = self.cache()
                cache.record_many(
                    [cache_record(payload) for payload in self.payloads(request)]
                )
        except BacktestCacheError as exc:
            raise PlatformError(
                "completed platform backtest cache could not be updated"
            ) from exc

    def check(self, params):
        settings = params.get("settings")
        if not isinstance(settings, dict):
            raise PlatformError("simulation cache check requires fixed settings")
        expressions = params.get("expressions")
        if (
            not isinstance(expressions, list)
            or not expressions
            or any(
                not isinstance(expr, str) or not expr.strip() for expr in expressions
            )
        ):
            raise PlatformError("Regular cache check requires expressions")
        request = {
            "settings": settings,
            "variants": [{"expression": expr} for expr in expressions],
        }
        payloads = self.payloads(request)
        self.assert_uncached(payloads)
        self.assert_no_pending(
            {submission_key(payload) for payload in payloads}, self.identity.namespace()
        )
        return {"status": "clear"}

    def _history_stage(self, stage, cutoff):
        endpoint = "/users/self/alphas"

        def query(upper, lower=None):
            params = {
                "stage": stage,
                "order": "dateCreated",
                "dateCreated<": upper.isoformat().replace("+00:00", "Z"),
            }
            if lower is not None:
                after = lower - timedelta(microseconds=1)
                params["dateCreated>"] = after.isoformat().replace("+00:00", "Z")
            return params

        def head(params):
            page = self.transport.json(
                self.transport.request(
                    "GET", endpoint, params={**params, "limit": 1, "offset": 0}
                )
            )
            count = page.get("count") if isinstance(page, dict) else None
            rows = page.get("results") if isinstance(page, dict) else None
            if (
                type(count) is not int
                or count < 0
                or not isinstance(rows, list)
                or len(rows) != min(1, count)
            ):
                raise PlatformError("platform Alpha history count is unreadable")
            return count, rows

        params = query(cutoff)
        count, first = head(params)
        if count < self.ALPHA_HISTORY_CAP:
            rows = self.transport.paginate(endpoint, params) if count else []
            if len(rows) != count:
                raise PlatformError("platform Alpha history count changed")
            yield from rows
            return
        try:
            oldest = datetime.fromisoformat(
                first[0]["dateCreated"].replace("Z", "+00:00")
            )
            if oldest.utcoffset() is None or oldest >= cutoff:
                raise ValueError("invalid history window")
            oldest = oldest.astimezone(timezone.utc)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise PlatformError("oldest Alpha timestamp is unavailable") from exc
        windows = [(oldest, cutoff)]
        while windows:
            lower, upper = windows.pop()
            params = query(upper, lower)
            count, _ = head(params)
            if count >= self.ALPHA_HISTORY_CAP:
                middle = lower + (upper - lower) / 2
                if not lower < middle < upper:
                    raise PlatformError(
                        "platform Alpha history exceeds the cap at one timestamp"
                    )
                windows.extend(((middle, upper), (lower, middle)))
                continue
            rows = self.transport.paginate(endpoint, params) if count else []
            if len(rows) != count:
                raise PlatformError("platform Alpha history count changed")
            yield from rows

    def sync(self):
        cutoff = datetime.now(timezone.utc)
        summary = {
            "cutoff": cutoff.isoformat(),
            "scanned": {},
            "indexed": 0,
            "skipped": 0,
            "duplicate_across_stages": 0,
        }
        records, seen = [], set()
        for stage in ("IS", "OS"):
            stage_ids = set()
            for alpha in self._history_stage(stage, cutoff):
                alpha_id = _component(alpha.get("id"), "Alpha ID")
                if alpha_id in stage_ids:
                    raise PlatformError(f"duplicate Alpha in {stage} history")
                stage_ids.add(alpha_id)
                if alpha_id in seen:
                    summary["duplicate_across_stages"] += 1
                    continue
                seen.add(alpha_id)
                payload = history_payload(alpha)
                if payload is None and alpha.get("type") in {None, "REGULAR"}:
                    detail = self.transport.json(
                        self.transport.request("GET", f"/alphas/{alpha_id}")
                    )
                    if not isinstance(detail, dict) or detail.get("id") != alpha_id:
                        raise PlatformError("platform Alpha history readback mismatch")
                    payload = history_payload(detail)
                if payload is None:
                    summary["skipped"] += 1
                else:
                    records.append(cache_record(payload))
            summary["scanned"][stage] = len(stage_ids)
        with SubmissionGate(self.shared_state):
            cache = self.cache()
            summary["indexed"] = sum(cache.record_many(records))
            summary["eligible"] = len(records)
            summary["status"] = "complete"
            atomic_write_json(cache.path.with_name("last_sync.json"), summary)
        return summary

    def cache(self):
        namespace = self.identity.namespace()
        if namespace is None:
            raise PlatformError(
                "BRAIN account identity is required for the backtest cache"
            )
        return BacktestCache(
            self.shared_state / "platform" / "backtests" / namespace / "completed.cache"
        )
