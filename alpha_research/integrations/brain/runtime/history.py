"""Account backtest history, exact cache identity and duplicate guards."""
from datetime import datetime, timedelta, timezone
import re
from alpha_research.progress import write_progress
from alpha_research.simulation.cache import BacktestCacheError
from alpha_research.simulation.platform_cache import cache_record, history_payload, submission_key
from alpha_research.state.store import atomic_write_json, file_sha256
from alpha_research.state.operation_lock import SubmissionGate
from alpha_research.integrations.brain.common import PlatformError, _component


class SimulationHistoryMixin:
    def _simulation_payloads(self, request):
        settings = self._platform_settings(request["settings"])
        if request.get("type") == "SUPER":
            return [{"type": "SUPER", "settings": settings,
                     "selection": row["selection"], "combo": row["combo"]}
                    for row in request["variants"]]
        return [{"type": "REGULAR", "settings": settings, "regular": row["expression"]}
                for row in request["variants"]]


    def _assert_no_pending_submission(self, submission_keys, account):
        """Check durable POST markers under the submission gate before starting new work."""
        pending = 0
        for marker_path, marker in self._pending_post_markers(account):
            pending += 1
            request_digest = marker.get("request_sha256")
            keys = marker.get("submission_keys")
            if (not isinstance(keys, list) or not keys or
                    any(not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{64}", key)
                        for key in keys)):
                request_path = marker_path.with_suffix("").with_suffix(".request.json")
                if not request_path.is_file() or file_sha256(request_path) != request_digest:
                    raise PlatformError("pending simulation request evidence is unreadable")
                previous = self._simulation_payloads(self._load(request_path))
                keys = [submission_key(payload) for payload in previous]
            if submission_keys.intersection(keys):
                write_progress("同一回测请求已有待核对的提交记录，已跳过重复提交")
                raise PlatformError("identical simulation request is pending recovery; no simulation posted")
        return pending


    def _assert_platform_uncached(self, payloads):
        try:
            cache = self._platform_backtest_cache()
            records = [cache_record(payload) for payload in payloads]
            fingerprints = {cache.fingerprint(**record) for record in records}
            if len(fingerprints) != len(records):
                raise PlatformError("simulation request contains duplicate cache keys")
            if any(cache.find(**record) for record in records):
                raise PlatformError("platform backtest cache possible hit; no simulation posted")
        except BacktestCacheError as exc:
            raise PlatformError("platform backtest cache is unavailable") from exc


    def _record_platform_backtest(self, request):
        try:
            with SubmissionGate(self._shared_state):
                cache = self._platform_backtest_cache()
                cache.record_many([cache_record(payload)
                                   for payload in self._simulation_payloads(request)])
        except BacktestCacheError as exc:
            raise PlatformError("completed platform backtest cache could not be updated") from exc


    def check_simulation_cache(self, params):
        settings = params.get("settings")
        if not isinstance(settings, dict):
            raise PlatformError("simulation cache check requires fixed settings")
        expressions = params.get("expressions")
        if (not isinstance(expressions, list) or not expressions
                or any(not isinstance(expr, str) or not expr.strip() for expr in expressions)):
            raise PlatformError("Regular cache check requires expressions")
        request = {"settings": settings,
                   "variants": [{"expression": expr} for expr in expressions]}
        payloads = self._simulation_payloads(request)
        self._assert_platform_uncached(payloads)
        self._assert_no_pending_submission(
            {submission_key(payload) for payload in payloads}, self._account_namespace())
        return {"status": "clear"}


    def _history_stage(self, stage, cutoff):
        endpoint = "/users/self/alphas"

        def query(upper, lower=None):
            params = {"stage": stage, "order": "dateCreated",
                      "dateCreated<": upper.isoformat().replace("+00:00", "Z")}
            if lower is not None:
                after = lower - timedelta(microseconds=1)
                params["dateCreated>"] = after.isoformat().replace("+00:00", "Z")
            return params

        def head(params):
            page = self._json(self._request("GET", endpoint, params={
                **params, "limit": 1, "offset": 0}))
            count = page.get("count") if isinstance(page, dict) else None
            rows = page.get("results") if isinstance(page, dict) else None
            if type(count) is not int or count < 0 or not isinstance(rows, list) or len(rows) != min(1, count):
                raise PlatformError("platform Alpha history count is unreadable")
            return count, rows

        params = query(cutoff)
        count, first = head(params)
        if count < self.ALPHA_HISTORY_CAP:
            rows = self._paginate(endpoint, params) if count else []
            if len(rows) != count:
                raise PlatformError("platform Alpha history count changed")
            yield from rows
            return
        try:
            oldest = datetime.fromisoformat(first[0]["dateCreated"].replace("Z", "+00:00"))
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
                    raise PlatformError("platform Alpha history exceeds the cap at one timestamp")
                windows.extend(((middle, upper), (lower, middle)))
                continue
            rows = self._paginate(endpoint, params) if count else []
            if len(rows) != count:
                raise PlatformError("platform Alpha history count changed")
            yield from rows


    def sync_backtest_cache(self):
        cutoff = datetime.now(timezone.utc)
        summary = {"cutoff": cutoff.isoformat(), "scanned": {}, "indexed": 0,
                   "skipped": 0, "duplicate_across_stages": 0}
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
                    detail = self._json(self._request("GET", f"/alphas/{alpha_id}"))
                    if not isinstance(detail, dict) or detail.get("id") != alpha_id:
                        raise PlatformError("platform Alpha history readback mismatch")
                    payload = history_payload(detail)
                if payload is None:
                    summary["skipped"] += 1
                else:
                    records.append(cache_record(payload))
            summary["scanned"][stage] = len(stage_ids)
        with SubmissionGate(self._shared_state):
            cache = self._platform_backtest_cache()
            summary["indexed"] = sum(cache.record_many(records))
            summary["eligible"] = len(records)
            summary["status"] = "complete"
            atomic_write_json(cache.path.with_name("last_sync.json"), summary)
        return summary
