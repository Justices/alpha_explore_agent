"""AlphaAuditReader owns its injected platform capabilities."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import time
from alpha_research.qualification.correlation import (
    correlate_prepared_pnl,
    prepare_pnl_series,
)
from alpha_research.qualification.gates import (
    local_self_correlation_state,
    parse_correlations,
    ra_correlation_check_state,
    terminal_correlation_check,
)
from alpha_research.state.store import atomic_write_json
from alpha_research.integrations.brain.common import PlatformError, _component
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.integrations.brain.runtime.evidence import read_platform_json


class AlphaAuditReader:
    def __init__(self, *, transport, workspace):
        self.transport = transport
        self.workspace = workspace
        self._local_self_results = {}
        self._recent_alpha_details = {}
        self._prefilter_batch = None
        self._prefilter_cache = {}

    def _save_pnl_evidence(self, alpha_id, payload):
        canonical = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()
        path = (
            self.workspace.require_case() / "correlations" / f"{alpha_id}_{digest}.json"
        )
        if path.exists():
            saved = json.dumps(
                read_platform_json(path),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            if hashlib.sha256(saved).hexdigest() != digest:
                raise PlatformError("saved PnL evidence changed")
        else:
            atomic_write_json(path, payload)
        return {"path": str(path), "sha256": digest}

    def _get_pnl(self, alpha_id, cache=None):
        pnls = cache.setdefault("pnls", {}) if cache is not None else {}
        if alpha_id not in pnls:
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
        alpha_id = _component(alpha_id, "Alpha ID")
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
            ra_state = ra_correlation_check_state(details)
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
                        ids.append(_component(item["id"], "Alpha ID"))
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
        if result["value"] is not None and result["value"] > limit:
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
                try:
                    delay = max(0.1, min(30.0, float(retry_after or 2)))
                except (TypeError, ValueError):
                    delay = 2.0
                time.sleep(delay)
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
                _component(value, "Alpha ID")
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

    def audit(self, params):
        """Read back current evidence and bind it to this project's local receipt."""
        paths = self.workspace.batch_paths(
            params.get("batch_id"),
            "production",
            params.get("case_key"),
            params.get("run_id"),
        )
        ids, entries = params.get("alpha_ids"), params.get("entries")
        contenders = params.get("contender_ids", ids)
        if (
            not isinstance(ids, list)
            or not ids
            or len(set(ids)) != len(ids)
            or not isinstance(entries, dict)
            or not isinstance(contenders, list)
        ):
            raise PlatformError("audit needs explicit Alpha IDs and local evidence")
        for alpha_id in ids + contenders:
            _component(alpha_id, "Alpha ID")
        same_batch = params.get("batch_id") == self._prefilter_batch
        self._local_self_results = {}
        self._recent_alpha_details = {}
        if not same_batch:
            self._prefilter_batch = None
            self._prefilter_cache = {}
        request, receipt = (
            read_platform_json(paths["request"]),
            read_platform_json(paths["receipt"]),
        )
        progress, saved = (
            read_platform_json(paths["progress"]),
            read_platform_json(paths["output"]),
        )
        bound = (
            isinstance(request, dict)
            and isinstance(receipt, dict)
            and isinstance(progress, dict)
            and isinstance(saved, list)
            and progress.get("status") == "COMPLETE"
            and progress.get("request_sha256")
            == hashlib.sha256(paths["request"].read_bytes()).hexdigest()
            and progress.get("receipt_sha256")
            == hashlib.sha256(paths["receipt"].read_bytes()).hexdigest()
            and progress.get("output_sha256")
            == hashlib.sha256(paths["output"].read_bytes()).hexdigest()
            and receipt.get("dataset") == request.get("dataset_id")
            and receipt.get("variants") == request.get("variants")
            and isinstance(request.get("settings"), dict)
            and receipt.get("settings")
            == SimulationSettings.to_platform(request.get("settings", {}))
        )
        variants = receipt.get("variants") if isinstance(receipt, dict) else None
        admissions = (
            receipt.get("field_admissions") if isinstance(receipt, dict) else None
        )
        results = []
        local_correlation_cache = {}
        if same_batch:
            self._prefilter_cache = local_correlation_cache
        for alpha_id in ids:
            details = self.transport.json(
                self.transport.request("GET", "/alphas/" + alpha_id)
            )
            pending, failures = [], []
            entry = entries.get(alpha_id)
            admission = None
            try:
                if not bound or not isinstance(entry, dict):
                    raise ValueError("missing evidence")
                if (
                    Path(entry["receipt"]).resolve() != paths["receipt"].resolve()
                    or Path(entry["results"]).resolve() != paths["output"].resolve()
                    or entry.get("dataset") != receipt.get("dataset")
                ):
                    raise ValueError("incorrect receipt location")
                indices = [
                    i
                    for i, row in enumerate(variants)
                    if isinstance(row, dict) and row.get("name") == entry.get("variant")
                ]
                matching = [
                    row
                    for row in saved
                    if isinstance(row, dict) and row.get("alpha_id") == alpha_id
                ]
                if len(indices) != 1 or len(matching) != 1:
                    raise ValueError("ambiguous Alpha binding")
                index = indices[0]
                variant = variants[index]
                admission = admissions[index]
                if (
                    matching[0].get("expression") != variant.get("expression")
                    or matching[0].get("name") != variant.get("name")
                    or not isinstance(admission, dict)
                    or admission.get("passed") is not True
                ):
                    raise ValueError("field or expression binding mismatch")
                created = datetime.fromisoformat(
                    receipt["created_at"].replace("Z", "+00:00")
                )
                simulated = datetime.fromisoformat(
                    details["dateCreated"].replace("Z", "+00:00")
                )
                if (
                    created.tzinfo is None
                    or simulated.tzinfo is None
                    or created > simulated
                ):
                    raise ValueError("receipt is not pre-backtest")
            except (
                OSError,
                KeyError,
                TypeError,
                IndexError,
                ValueError,
                AttributeError,
            ):
                pending.append("pre_backtest_evidence_unverified")
                admission = None
            if not isinstance(details, dict) or details.get("id") != alpha_id:
                raise PlatformError("audit Alpha readback is unavailable")
            is_data = details.get("is")
            if not isinstance(is_data, dict):
                risk_state = "unreadable"
                pending.append("risk_neutralized_unavailable")
            elif "riskNeutralized" not in is_data:
                risk_state = "absent"
            elif not isinstance(is_data["riskNeutralized"], dict):
                risk_state = "unreadable"
                pending.append("risk_neutralized_unavailable")
            else:
                risk_state = "present"
                for metric in ("sharpe", "fitness", "margin"):
                    value = is_data["riskNeutralized"].get(metric)
                    try:
                        readable = not isinstance(value, bool) and math.isfinite(
                            float(value)
                        )
                    except (TypeError, ValueError, OverflowError):
                        readable = False
                    if not readable:
                        pending.append("risk_neutralized_" + metric + "_unavailable")
            ra_state = ra_correlation_check_state(details)
            eligible = ra_state == "pass"
            if ra_state != "pass":
                pending.append("ra_checks_unsettled_or_unavailable")
            others = [other for other in contenders if other != alpha_id]
            raw_correlations = {}
            local_self = None
            if eligible:
                try:
                    local_self = self.local_self(
                        alpha_id,
                        params.get("self_corr_max"),
                        cache=local_correlation_cache,
                    )
                    if same_batch:
                        self._local_self_results[alpha_id] = local_self
                    latest_details = local_self.get("ra_details")
                    if isinstance(latest_details, dict):
                        # Only qualification-relevant facts determine whether
                        # the earlier receipt-bound audit snapshot changed.
                        if any(latest_details.get(key) != details.get(key)
                               for key in ("id", "type", "settings", "regular", "is")):
                            pending.append("ra_changed_during_prefilter")
                        details = latest_details
                    if local_self.get("ra_state") == "fail":
                        failures.append("ra_failed_count")
                    local_state = local_self_correlation_state(
                        local_self, params.get("self_corr_max")
                    )
                    if local_state == "pass":
                        raw_correlations = self.correlations(
                            alpha_id, others, cache=local_correlation_cache
                        )
                    elif local_state == "fail":
                        pending.append(
                            "platform_correlation_skipped_after_local_self_failure"
                        )
                    else:
                        pending.append("local_self_correlation_unavailable")
                except PlatformError:
                    pending.append("local_self_correlation_unavailable")
            correlations = parse_correlations(raw_correlations, others)
            if correlations.get("prod") is None or correlations.get("self") is None:
                pending.append("individual_correlation_unavailable")
            pairs = []
            for other in others:
                value = correlations.get("pairwise", {}).get(other)
                if value is None:
                    pending.append("pairwise_correlation_unavailable")
                else:
                    pairs.append(
                        {
                            "pair": [alpha_id, other],
                            "corr": value,
                            "verdict": "measured",
                        }
                    )
            reviews = entry.get("reviews") if isinstance(entry, dict) else None
            for kind in ("robustness", "tradeoff"):
                review = reviews.get(kind) if isinstance(reviews, dict) else None
                if (
                    not isinstance(review, dict)
                    or review.get("status") not in {"clear", "resolved"}
                    or not isinstance(review.get("evidence"), str)
                    or not review["evidence"].strip()
                ):
                    pending.append(kind + "_review")
            regular = details.get("regular")
            expression = regular.get("code") if isinstance(regular, dict) else None
            pending = sorted(set(pending))
            results.append(
                {
                    "alpha_id": alpha_id,
                    "raw_details": details,
                    "expression": expression,
                    "field_admission": admission,
                    "risk_neutralized_state": risk_state,
                    "local_self_correlation": local_self,
                    "correlation_raw": raw_correlations,
                    "prod_corr": correlations.get("prod"),
                    "self_corr": correlations.get("self"),
                    "pairwise": pairs,
                    "pairwise_state": (
                        "not_applicable"
                        if not others
                        else "evaluated"
                        if pairs
                        else "unavailable"
                    ),
                    "candidate_metric_failures": [],
                    "gate_failures": failures,
                    "gate_pending": pending,
                    "audit_kind": "local_evidence",
                    "evidence_complete": not failures and not pending,
                    "candidate_status": "evidence_complete"
                    if not failures and not pending
                    else "checks_pending",
                }
            )
        audit_id = _component(params.get("audit_id") or params["batch_id"], "audit ID")
        audit_path = self.workspace.case_root / "audits" / f"{audit_id}.json"
        atomic_write_json(audit_path, results)
        return {"results": results, "audit_path": str(audit_path)}

    def check_local(self, params):
        alpha_id = _component(params.get("alpha_id"), "Alpha ID")
        batch_id = params.get("batch_id")
        cache = None
        if batch_id is not None:
            batch_id = _component(batch_id, "batch ID")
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
        alpha_id = _component(params.get("alpha_id"), "Alpha ID")
        if (
            params.get("batch_id") is not None
            and _component(params["batch_id"], "batch ID") != self._prefilter_batch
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
        if ra_correlation_check_state(details) != "pass":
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
