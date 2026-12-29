"""AlphaAuditReader owns its injected platform capabilities."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import hashlib
import json
import math
import time
from alpha_research.qualification.correlation import (
    correlate_prepared_pnl,
    prepare_pnl_series,
)
from alpha_research.qualification.gates import (
    local_self_correlation_state,
    terminal_correlation_check,
)
from alpha_research.qualification.applicability import classify, projection
from alpha_research.integrations.brain.common import PlatformError, path_component


class AlphaAuditReader:
    def __init__(self, *, transport, retain_pnl):
        self.transport = transport
        self.retain_pnl = retain_pnl
        self._local_self_results = {}
        self._recent_alpha_details = {}
        self._prefilter_batch = None
        self._prefilter_cache = {}
        self._verify = lambda details: classify(details, "regular")["state"]
        self._active = lambda: None

    def bind_round(self, verify, active):
        self._verify = verify
        self._active = active
        self._local_self_results.clear()
        self._recent_alpha_details.clear()
        self._prefilter_cache.clear()

    def _save_pnl_evidence(self, alpha_id, payload):
        canonical = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()
        return self.retain_pnl(alpha_id, digest, payload)

    def _get_pnl(self, alpha_id, cache=None):
        pnls = cache.setdefault("pnls", {}) if cache is not None else {}
        if alpha_id not in pnls:
            self._active()
            payload = self.transport.json(
                self.transport.request("GET", f"/alphas/{alpha_id}/recordsets/pnl")
            )
            if cache is None:
                return payload
            prepared = prepare_pnl_series(payload)
            if prepared is None:
                return payload
            pnls[alpha_id] = payload
            cache.setdefault("prepared_pnls", {})[alpha_id] = prepared
        return pnls[alpha_id]

    @staticmethod
    def _compare_pnl(alpha_id, target, other, other_pnl, cache, *, window_years=None):
        # The raw and prepared views have exactly the same batch/audit lifetime.
        # Never cache missing/incomplete data or the final correlation verdict.
        prepared = (cache or {}).get("prepared_pnls", {})
        left = prepared.get(alpha_id) or prepare_pnl_series(target)
        right = prepared.get(other) or prepare_pnl_series(other_pnl)
        return correlate_prepared_pnl(left, right, window_years=window_years)

    def local_self(self, alpha_id, limit, *, cache=None):
        """Compare the Alpha against the complete same-region non-PPAC OS pool."""
        alpha_id = path_component(alpha_id, "Alpha ID")
        try:
            valid_limit = (
                not isinstance(limit, bool)
                and isinstance(limit, (int, float))
                and math.isfinite(limit)
                and 0 <= limit <= 1
            )
        except OverflowError:
            valid_limit = False
        if not valid_limit:
            raise PlatformError("local self-correlation limit is unavailable")
        if self.retain_pnl is None:
            self.workspace.require_case()
        result = {
            "status": "pending",
            "value": None,
            "complete": False,
            "comparison_count": 0,
            "window_years": 4,
            "limit": limit,
            "missing": [],
            "comparisons": [],
        }
        try:
            details = self.transport.json(
                self.transport.request("GET", f"/alphas/{alpha_id}")
            )
            settings = details.get("settings") if isinstance(details, dict) else None
            region = settings.get("region") if isinstance(settings, dict) else None
            if (
                not isinstance(details, dict)
                or details.get("id") != alpha_id
                or not isinstance(region, str)
                or not region
            ):
                raise PlatformError("Alpha region is unavailable")
            ra_state = self._verify(details)
            result["ra_state"] = ra_state
            # Expose the actual fresh RA/metric snapshot even on PASS.
            # The Case owner must not evaluate an earlier, different snapshot.
            result["ra_details"] = details
            if ra_state != "pass":
                result["reason"] = "ra_checks_" + ra_state
                return result
            self._recent_alpha_details[alpha_id] = details
            pools = cache.setdefault("pools", {}) if cache is not None else {}
            region_key = region.upper()
            if region_key not in pools:
                self._active()
                pool = self.transport.paginate(
                    "/users/self/alphas", {"stage": "OS", "order": "-dateSubmitted"}
                )
                ids = []
                for item in pool:
                    item_settings = item.get("settings")
                    other_region = (
                        item_settings.get("region")
                        if isinstance(item_settings, dict)
                        else None
                    )
                    if not isinstance(other_region, str) or not other_region:
                        raise PlatformError("OS pool region is unavailable")
                    if other_region.upper() != region_key:
                        continue
                    classifications = item.get("classifications")
                    if not isinstance(classifications, list) or any(
                        not isinstance(row, dict)
                        or not isinstance(row.get("name"), str)
                        for row in classifications
                    ):
                        raise PlatformError("OS pool classifications are unavailable")
                    if not any(
                        row["name"] == "Power Pool Alpha" for row in classifications
                    ):
                        ids.append(path_component(item["id"], "Alpha ID"))
                pools[region_key] = ids
            comparators = [other for other in pools[region_key] if other != alpha_id]
            if not comparators:
                result["reason"] = "no_eligible_os_comparators"
                return result

            target = self._get_pnl(alpha_id, cache)
        except PlatformError:
            result["reason"] = "local_self_evidence_unavailable"
            return result
        for other in comparators:
            try:
                other_pnl = self._get_pnl(other, cache)
                evidence = self._compare_pnl(alpha_id, target, other, other_pnl, cache,
                                             window_years=4)
                if evidence is None:
                    raise PlatformError("local self PnL comparison is unavailable")
                evidence["alpha_id"] = other
                evidence["alpha_pnl"] = self._save_pnl_evidence(alpha_id, target)
                evidence["other_pnl"] = self._save_pnl_evidence(other, other_pnl)
                result["comparisons"].append(evidence)
            except (PlatformError, OSError, TypeError, ValueError):
                result["missing"].append(other)
        values = [abs(row["correlation"]) for row in result["comparisons"]]
        result["comparison_count"] = len(values)
        result["value"] = max(values) if values else None
        result["complete"] = bool(values) and not result["missing"]
        if result["value"] is not None and result["value"] >= limit:
            result["status"] = "fail"
            result["reason"] = "local_self_limit_exceeded"
        elif result["complete"]:
            result["status"] = "pass"
            result["reason"] = "all_local_self_comparisons_complete"
        else:
            result["reason"] = "local_self_comparisons_incomplete"
        return result

    def _correlation_data(self, alpha_id, endpoint):
        for attempt in range(5):
            self._active()
            response = self.transport.request(
                "GET", f"/alphas/{alpha_id}/correlations/{endpoint}"
            )
            retry_after = response.headers.get("Retry-After")
            try:
                data = self.transport.json(response)
            except PlatformError:
                if retry_after is None and response.status_code != 202:
                    raise
                data = None
            pending = response.status_code == 202 or (
                retry_after is not None and not data
            )
            if not pending:
                return data
            if attempt < 4:
                from alpha_research.integrations.brain.retry import retry_seconds
                remaining = max(0.1, min(30.0, retry_seconds(retry_after, default=2.0)))
                while remaining > 0:
                    self._active()
                    interval = min(1, remaining)
                    time.sleep(interval)
                    remaining -= interval
        raise PlatformError("platform correlation is still pending")

    def _individual_correlations(self, alpha_id, platform_checks):
        """Collect PC and SC after the caller's fresh RA/local-self gates.

        The two read-only endpoints are independent. Their Retry-After waits
        can overlap; the existing account HTTP session still serializes actual
        requests. Workers never own Case state, caches, audit files or POSTs.
        """
        endpoints = (("production", "prod", "PROD_CORRELATION"),
                     ("self", "self", "SELF_CORRELATION"))
        checks, missing = {}, []

        def read(endpoint):
            try:
                return {"correlation_data": self._correlation_data(alpha_id, endpoint)}
            except PlatformError as exc:
                return {"correlation_data": None, "error": type(exc).__name__}

        for name, endpoint, check_name in endpoints:
            check = terminal_correlation_check(platform_checks, check_name)
            if check is not None:
                checks[name] = {"platform_check": check}
            else:
                missing.append((name, endpoint))
        if len(missing) == 2:
            # Join both workers before returning even on an unexpected error.
            # Each context is independent; no concurrent writer is introduced.
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="brain-corr-read") as pool:
                futures = {name: pool.submit(copy_context().run, read, endpoint)
                           for name, endpoint in missing}
                for name, _ in missing:
                    checks[name] = futures[name].result()
        elif missing:
            name, endpoint = missing[0]
            checks[name] = read(endpoint)
        return {name: checks[name] for name, _, _ in endpoints}

    def correlations(self, alpha_id, contender_ids=None, *, cache=None):
        if contender_ids is None:
            contender_ids = []
        if not isinstance(contender_ids, list):
            raise PlatformError("case contenders must be an explicit list")
        others = list(
            dict.fromkeys(
                path_component(value, "Alpha ID")
                for value in contender_ids
                if value != alpha_id
            )
        )
        details = self._recent_alpha_details.get(alpha_id) or {}
        is_data = details.get("is") if isinstance(details, dict) else None
        platform_checks = is_data.get("checks") if isinstance(is_data, dict) else None
        checks = self._individual_correlations(alpha_id, platform_checks)
        pairs, unavailable = {}, []
        if others:
            try:
                target = self._get_pnl(alpha_id, cache)
            except PlatformError:
                target = None
            for other in others:
                if target is None:
                    unavailable.append(other)
                    continue
                try:
                    other_pnl = self._get_pnl(other, cache)
                    evidence = self._compare_pnl(alpha_id, target, other, other_pnl, cache)
                    if evidence is None:
                        raise PlatformError("case PnL correlation is unavailable")
                    evidence["alpha_pnl"] = self._save_pnl_evidence(alpha_id, target)
                    evidence["other_pnl"] = self._save_pnl_evidence(other, other_pnl)
                    pairs[other] = evidence
                except (PlatformError, OSError, TypeError, ValueError):
                    unavailable.append(other)
        return {
            "alpha_id": alpha_id,
            "checks": checks,
            "case_pairwise": pairs,
            "case_pairwise_unavailable": unavailable,
        }

    def check_local(self, params):
        alpha_id = path_component(params.get("alpha_id"), "Alpha ID")
        batch_id = params.get("batch_id")
        cache = None
        if batch_id is not None:
            batch_id = path_component(batch_id, "batch ID")
            if batch_id != self._prefilter_batch:
                self._prefilter_batch = batch_id
                self._prefilter_cache = {}
                self._local_self_results = {}
                self._recent_alpha_details = {}
            cache = self._prefilter_cache
        result = self.local_self(alpha_id, params.get("self_corr_max"), cache=cache)
        self._local_self_results[alpha_id] = result
        return result

    def check_platform(self, params):
        alpha_id = path_component(params.get("alpha_id"), "Alpha ID")
        if (
            params.get("batch_id") is not None
            and path_component(params["batch_id"], "batch ID") != self._prefilter_batch
        ):
            raise PlatformError("platform correlation belongs to a different batch")
        # Independent gateway-side ordering guard: refresh details and
        # require all readable RA checks to be terminal PASS before PC/SC.
        details = self.transport.json(
            self.transport.request("GET", f"/alphas/{alpha_id}")
        )
        if not isinstance(details, dict) or details.get("id") != alpha_id:
            self._local_self_results.pop(alpha_id, None)
            self._recent_alpha_details.pop(alpha_id, None)
            raise PlatformError("Alpha details are unavailable for correlation")
        previous = self._recent_alpha_details.get(alpha_id)
        if (self._verify(details) != "pass" or previous is None
                or projection(previous, None) != projection(details, None)):
            self._local_self_results.pop(alpha_id, None)
            self._recent_alpha_details.pop(alpha_id, None)
            raise PlatformError(
                "PC/SC correlation is forbidden until RA checks all PASS"
            )
        local = self._local_self_results.get(alpha_id)
        if local_self_correlation_state(local, params.get("self_corr_max")) != "pass":
            raise PlatformError(
                "PC/SC correlation is forbidden until local self-correlation is complete and PASS"
            )
        self._recent_alpha_details[alpha_id] = details
        cache = self._prefilter_cache if params.get("batch_id") is not None else None
        return self.correlations(alpha_id, params.get("contender_ids"), cache=cache)
