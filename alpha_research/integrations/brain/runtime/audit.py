"""Platform Alpha readback, tagging and qualification evidence responsibilities for the shared BRAIN PlatformRuntime."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import time
from alpha_research.qualification.correlation import pairwise_pnl_correlation, parse_pnl_recordset
from alpha_research.qualification.gates import (local_self_correlation_state, parse_correlations,
                         ra_correlation_check_state, terminal_correlation_check)
from alpha_research.progress import write_progress
from alpha_research.simulation.tags import diagnostic_properties, research_tags
from alpha_research.state.store import StopSignals, atomic_write_json, file_sha256, read_json
from alpha_research.state.records import ResearchRecordStore
from alpha_research.integrations.brain.common import PlatformError, _component


class AuditMixin:
    def _apply_completed_tags(self, rows, request_digest):
        for row in rows:
            alpha_id = row["alpha_id"]
            try:
                plan_path = self._tag_plan_path(alpha_id)
                plan = read_json(plan_path)
                if not isinstance(plan, dict) or plan.get("request_sha256") != request_digest:
                    continue
                receipt_path = plan_path.with_suffix(".receipt.json")
                receipt = read_json(receipt_path)
                if (isinstance(receipt, dict) and receipt.get("request_sha256") == request_digest
                        and receipt.get("status") in {"applied", "already_applied"}):
                    continue
                result = self.tag_alpha({"alpha_id": alpha_id, "apply": True})
            except Exception as exc:
                write_progress(f"回测已完成，Alpha {alpha_id} 标签待补 · {type(exc).__name__}")
            else:
                write_progress(f"Alpha {alpha_id} 已核验回测标签 · {result['status']}")

    def _tag_plan_path(self, alpha_id):
        namespace = self._account_namespace()
        if namespace is None:
            raise PlatformError("BRAIN account identity is required for tag plans")
        return self.root / "tag_plans" / namespace / f"{alpha_id}.json"

    def tag_alpha(self, params):
        alpha_id = _component(params.get("alpha_id"), "Alpha ID")
        plan_path = self._tag_plan_path(alpha_id)
        plan = self._load(plan_path)
        if not isinstance(plan, dict) or plan.get("alpha_id") != alpha_id:
            raise PlatformError("Alpha tag plan does not match the requested Alpha")
        request_path = Path(plan.get("request_ref", "")).resolve()
        if (not request_path.is_relative_to(self.root / "cases")
                or not request_path.is_file() or file_sha256(request_path) != plan.get("request_sha256")):
            raise PlatformError("Alpha tag plan research evidence is unavailable")
        output = request_path.with_suffix("").with_suffix(".json")
        progress = self._load(output.with_suffix(".progress.json"))
        if (not isinstance(progress, dict) or progress.get("status") != "COMPLETE"
                or progress.get("request_sha256") != plan["request_sha256"]
                or not output.is_file() or progress.get("output_sha256") != file_sha256(output)):
            raise PlatformError("Alpha tag plan has no completed simulation evidence")
        rows = self._load(output)
        if (not isinstance(rows, list)
                or sum(isinstance(row, dict) and row.get("alpha_id") == alpha_id
                       and row.get("success") is True for row in rows) != 1):
            raise PlatformError("Alpha tag plan does not match the completed simulation")
        endpoint = f"/alphas/{alpha_id}"
        details = self._json(self._request("GET", endpoint))
        if (not isinstance(details, dict) or details.get("id") != alpha_id
                or details.get("type") != plan.get("family")):
            raise PlatformError("Alpha tag plan readback does not match research evidence")
        existing = details.get("tags", [])
        if not isinstance(existing, list) or any(not isinstance(tag, str) for tag in existing):
            raise PlatformError("existing Alpha tags are unreadable")
        request = self._load(request_path)
        desired = research_tags(request)
        if not request["label"].startswith("probe_") and any(
               isinstance(row, dict) and row.get("name") == "Power Pool Alpha"
               for row in (details.get("classifications") or [])):
            desired.append("PowerPoolSelected")
        changes = {}
        merged = existing + [tag for tag in desired if tag not in existing]
        if merged != existing:
            changes["tags"] = merged
        if params.get("diagnostic") is True:
            if request["label"].startswith("probe_"):
                raise PlatformError("correlation tags apply only to production Alphas")
            if ra_correlation_check_state(details) != "pass":
                raise PlatformError("diagnostic tag requires current terminal RA evidence")
            records = [row for row in ResearchRecordStore(self.state_root.parent).list("candidate")
                       if row.get("alpha_id") == alpha_id]
            diagnostic = diagnostic_properties(max(records, key=lambda row: row["updated_at"])
                                               if records else None)
            if not diagnostic:
                raise PlatformError("diagnostic tag requires settled local or production correlation evidence")
            current_name = details.get("name") or ""
            if current_name and not current_name.startswith(("pc_", "sc_")):
                diagnostic.pop("name", None)
            changes.update({key: value for key, value in diagnostic.items()
                            if details.get(key) != value})
        if params.get("apply") is not True:
            return {"alpha_id": alpha_id, "status": "preview", "changes": changes}
        if changes:
            self._request("PATCH", endpoint, json=changes)
            latest = self._json(self._request("GET", endpoint))
            verified_tags = latest.get("tags") if isinstance(latest, dict) else None
            if (not isinstance(latest, dict) or latest.get("id") != alpha_id
                    or any(latest.get(key) != value for key, value in changes.items()
                           if key != "tags")
                    or not isinstance(verified_tags, list)
                    or any(not isinstance(tag, str) for tag in verified_tags)
                    or not set(merged).issubset(verified_tags)):
                raise PlatformError("Alpha tag write could not be verified by readback")
        result = {"alpha_id": alpha_id, "status": "applied" if changes else "already_applied",
                  "changes": changes}
        atomic_write_json(plan_path.with_suffix(".receipt.json"),
                          {**result, "request_sha256": plan["request_sha256"]})
        return result

    def _save_pnl_evidence(self, alpha_id, payload):
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":"), allow_nan=False).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()
        path = self._require_case() / "correlations" / f"{alpha_id}_{digest}.json"
        if path.exists():
            saved = json.dumps(self._load(path), ensure_ascii=False, sort_keys=True,
                               separators=(",", ":"), allow_nan=False).encode("utf-8")
            if hashlib.sha256(saved).hexdigest() != digest:
                raise PlatformError("saved PnL evidence changed")
        else:
            atomic_write_json(path, payload)
        return {"path": str(path), "sha256": digest}

    def _get_pnl(self, alpha_id, cache=None):
        pnls = cache.setdefault("pnls", {}) if cache is not None else {}
        if alpha_id not in pnls:
            payload = self._json(self._request("GET", f"/alphas/{alpha_id}/recordsets/pnl"))
            if cache is None or not parse_pnl_recordset(payload):
                return payload
            pnls[alpha_id] = payload
        return pnls[alpha_id]

    def _local_self_correlation(self, alpha_id, limit, *, cache=None):
        """Compare the Alpha against the complete same-region non-PPAC OS pool."""
        alpha_id = _component(alpha_id, "Alpha ID")
        try:
            valid_limit = (not isinstance(limit, bool) and isinstance(limit, (int, float))
                           and math.isfinite(limit) and 0 <= limit <= 1)
        except OverflowError:
            valid_limit = False
        if not valid_limit:
            raise PlatformError("local self-correlation limit is unavailable")
        self._require_case()
        result = {"status": "pending", "value": None, "complete": False,
                  "comparison_count": 0, "window_years": 4, "limit": limit,
                  "missing": [], "comparisons": []}
        try:
            details = self._json(self._request("GET", f"/alphas/{alpha_id}"))
            settings = details.get("settings") if isinstance(details, dict) else None
            region = settings.get("region") if isinstance(settings, dict) else None
            if not isinstance(details, dict) or details.get("id") != alpha_id or not isinstance(region, str) or not region:
                raise PlatformError("Alpha region is unavailable")
            ra_state = ra_correlation_check_state(details)
            result["ra_state"] = ra_state
            if ra_state != "pass":
                result["ra_details"] = details
            if ra_state != "pass":
                result["reason"] = "ra_checks_" + ra_state
                return result
            self._recent_alpha_details[alpha_id] = details
            pools = cache.setdefault("pools", {}) if cache is not None else {}
            region_key = region.upper()
            if region_key not in pools:
                pool = self._paginate("/users/self/alphas", {"stage": "OS", "order": "-dateSubmitted"})
                ids = []
                for item in pool:
                    item_settings = item.get("settings")
                    other_region = item_settings.get("region") if isinstance(item_settings, dict) else None
                    if not isinstance(other_region, str) or not other_region:
                        raise PlatformError("OS pool region is unavailable")
                    if other_region.upper() != region_key:
                        continue
                    classifications = item.get("classifications")
                    if (not isinstance(classifications, list) or any(
                            not isinstance(row, dict) or not isinstance(row.get("name"), str)
                            for row in classifications)):
                        raise PlatformError("OS pool classifications are unavailable")
                    if not any(row["name"] == "Power Pool Alpha" for row in classifications):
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
                evidence = pairwise_pnl_correlation(target, other_pnl, window_years=4)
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
            response = self._request("GET", f"/alphas/{alpha_id}/correlations/{endpoint}")
            retry_after = response.headers.get("Retry-After")
            try:
                data = self._json(response)
            except PlatformError:
                if retry_after is None and response.status_code != 202:
                    raise
                data = None
            pending = response.status_code == 202 or (retry_after is not None and not data)
            if not pending:
                return data
            if attempt < 4:
                try:
                    delay = max(0.1, min(30.0, float(retry_after or 2)))
                except (TypeError, ValueError):
                    delay = 2.0
                time.sleep(delay)
        raise PlatformError("platform correlation is still pending")

    def _correlations(self, alpha_id, contender_ids=None, *, cache=None):
        if contender_ids is None:
            contender_ids = []
        if not isinstance(contender_ids, list):
            raise PlatformError("case contenders must be an explicit list")
        others = list(dict.fromkeys(_component(value, "Alpha ID") for value in contender_ids
                                    if value != alpha_id))
        details = self._recent_alpha_details.get(alpha_id) or {}
        is_data = details.get("is") if isinstance(details, dict) else None
        platform_checks = is_data.get("checks") if isinstance(is_data, dict) else None
        checks = {}
        for name, endpoint, check_name in (("production", "prod", "PROD_CORRELATION"),
                                           ("self", "self", "SELF_CORRELATION")):
            check = terminal_correlation_check(platform_checks, check_name)
            if check is not None:
                checks[name] = {"platform_check": check}
                continue
            try:
                data = self._correlation_data(alpha_id, endpoint)
                checks[name] = {"correlation_data": data}
            except PlatformError as exc:
                checks[name] = {"correlation_data": None, "error": type(exc).__name__}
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
                    evidence = pairwise_pnl_correlation(target, other_pnl)
                    if evidence is None:
                        raise PlatformError("case PnL correlation is unavailable")
                    evidence["alpha_pnl"] = self._save_pnl_evidence(alpha_id, target)
                    evidence["other_pnl"] = self._save_pnl_evidence(other, other_pnl)
                    pairs[other] = evidence
                except (PlatformError, OSError, TypeError, ValueError):
                    unavailable.append(other)
        return {"alpha_id": alpha_id, "checks": checks,
                "case_pairwise": pairs, "case_pairwise_unavailable": unavailable}

    def audit_alphas(self, params):
        """Read back current evidence and bind it to this project's local receipt."""
        paths = self._batch_paths(params.get("batch_id"), "production",
                                  params.get("case_key"), params.get("run_id"))
        ids, entries = params.get("alpha_ids"), params.get("entries")
        contenders = params.get("contender_ids", ids)
        if (not isinstance(ids, list) or not ids or len(set(ids)) != len(ids)
                or not isinstance(entries, dict) or not isinstance(contenders, list)):
            raise PlatformError("audit needs explicit Alpha IDs and local evidence")
        for alpha_id in ids + contenders:
            _component(alpha_id, "Alpha ID")
        same_batch = params.get("batch_id") == self._prefilter_batch
        self._local_self_results = {}
        self._recent_alpha_details = {}
        if not same_batch:
            self._prefilter_batch = None
            self._prefilter_cache = {}
        request, receipt = self._load(paths["request"]), self._load(paths["receipt"])
        progress, saved = self._load(paths["progress"]), self._load(paths["output"])
        bound = (isinstance(request, dict) and isinstance(receipt, dict)
                 and isinstance(progress, dict) and isinstance(saved, list)
                 and progress.get("status") == "COMPLETE"
                 and progress.get("request_sha256") == hashlib.sha256(paths["request"].read_bytes()).hexdigest()
                 and progress.get("receipt_sha256") == hashlib.sha256(paths["receipt"].read_bytes()).hexdigest()
                 and progress.get("output_sha256") == hashlib.sha256(paths["output"].read_bytes()).hexdigest()
                 and receipt.get("dataset") == request.get("dataset_id")
                 and receipt.get("variants") == request.get("variants")
                 and isinstance(request.get("settings"), dict)
                 and receipt.get("settings") == self._platform_settings(request.get("settings", {})))
        variants = receipt.get("variants") if isinstance(receipt, dict) else None
        admissions = receipt.get("field_admissions") if isinstance(receipt, dict) else None
        results = []
        local_correlation_cache = {}
        if same_batch:
            self._prefilter_cache = local_correlation_cache
        for alpha_id in ids:
            details = self._json(self._request("GET", "/alphas/" + alpha_id))
            pending, failures = [], []
            entry = entries.get(alpha_id)
            admission = None
            try:
                if not bound or not isinstance(entry, dict):
                    raise ValueError("missing evidence")
                if (Path(entry["receipt"]).resolve() != paths["receipt"].resolve()
                        or Path(entry["results"]).resolve() != paths["output"].resolve()
                        or entry.get("dataset") != receipt.get("dataset")):
                    raise ValueError("incorrect receipt location")
                indices = [i for i, row in enumerate(variants)
                           if isinstance(row, dict) and row.get("name") == entry.get("variant")]
                matching = [row for row in saved if isinstance(row, dict) and row.get("alpha_id") == alpha_id]
                if len(indices) != 1 or len(matching) != 1:
                    raise ValueError("ambiguous Alpha binding")
                index = indices[0]
                variant = variants[index]
                admission = admissions[index]
                if (matching[0].get("expression") != variant.get("expression")
                        or matching[0].get("name") != variant.get("name")
                        or not isinstance(admission, dict) or admission.get("passed") is not True):
                    raise ValueError("field or expression binding mismatch")
                created = datetime.fromisoformat(receipt["created_at"].replace("Z", "+00:00"))
                simulated = datetime.fromisoformat(details["dateCreated"].replace("Z", "+00:00"))
                if created.tzinfo is None or simulated.tzinfo is None or created > simulated:
                    raise ValueError("receipt is not pre-backtest")
            except (OSError, KeyError, TypeError, IndexError, ValueError, AttributeError):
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
                        readable = not isinstance(value, bool) and math.isfinite(float(value))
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
                    local_self = self._local_self_correlation(
                        alpha_id, params.get("self_corr_max"), cache=local_correlation_cache)
                    if same_batch:
                        self._local_self_results[alpha_id] = local_self
                    latest_details = local_self.get("ra_details")
                    if isinstance(latest_details, dict) and latest_details != details:
                        details = latest_details
                        pending.append("ra_changed_during_prefilter")
                    if local_self.get("ra_state") == "fail":
                        failures.append("ra_failed_count")
                    local_state = local_self_correlation_state(local_self, params.get("self_corr_max"))
                    if local_state == "pass":
                        raw_correlations = self._correlations(alpha_id, others, cache=local_correlation_cache)
                    elif local_state == "fail":
                        pending.append("platform_correlation_skipped_after_local_self_failure")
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
                    pairs.append({"pair": [alpha_id, other], "corr": value, "verdict": "measured"})
            reviews = entry.get("reviews") if isinstance(entry, dict) else None
            for kind in ("robustness", "tradeoff"):
                review = reviews.get(kind) if isinstance(reviews, dict) else None
                if (not isinstance(review, dict) or review.get("status") not in {"clear", "resolved"}
                        or not isinstance(review.get("evidence"), str) or not review["evidence"].strip()):
                    pending.append(kind + "_review")
            regular = details.get("regular")
            expression = regular.get("code") if isinstance(regular, dict) else None
            pending = sorted(set(pending))
            results.append({"alpha_id": alpha_id, "raw_details": details,
                "expression": expression, "field_admission": admission,
                "risk_neutralized_state": risk_state,
                "local_self_correlation": local_self,
                "correlation_raw": raw_correlations,
                "prod_corr": correlations.get("prod"), "self_corr": correlations.get("self"),
                "pairwise": pairs, "pairwise_state": ("not_applicable" if not others else
                                                        "evaluated" if pairs else "unavailable"),
                "candidate_metric_failures": [], "gate_failures": failures, "gate_pending": pending,
                "audit_kind": "local_evidence", "evidence_complete": not failures and not pending,
                "candidate_status": "evidence_complete" if not failures and not pending else "checks_pending"})
        audit_id = _component(params.get("audit_id") or params["batch_id"], "audit ID")
        audit_path = self.case_root / "audits" / f"{audit_id}.json"
        atomic_write_json(audit_path, results)
        return {"results": results, "audit_path": str(audit_path)}

    def readonly_probe_datasets(self, params):
        """One GET page only; no case, cache, history or Alpha mutation."""
        scope = self._scope(params)
        page = self._json(self._request(
            "GET", "/data-sets",
            params={**scope, "limit": 1, "offset": 0}))
        if (not isinstance(page, dict)
                or type(page.get("count")) is not int
                or page["count"] < 0
                or not isinstance(page.get("results"), list)
                or len(page["results"]) > 1
                or (page["count"] > 0 and not page["results"])):
            raise PlatformError("read-only dataset catalog response invalid")
        return {"scope": scope, "dataset_count": page["count"],
                "catalog_readable": True}
