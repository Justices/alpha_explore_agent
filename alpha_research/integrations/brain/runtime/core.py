"""Platform runtime lifecycle and transport helpers responsibilities for the shared BRAIN PlatformRuntime."""
import hashlib
import json
import re
import time
from concurrent.futures import Future, ThreadPoolExecutor, FIRST_COMPLETED, wait
from urllib.parse import urljoin, urlsplit
from alpha_research.qualification.gates import (local_self_correlation_state, parse_correlations,
                         ra_correlation_check_state, terminal_correlation_check)
from alpha_research.simulation.tags import diagnostic_properties, research_tags
from alpha_research.state.store import StopSignals, atomic_write_json, file_sha256, read_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.integrations.brain.catalog_error_codes import catalog_stage
from alpha_research.integrations.brain.common import PlatformError, _component


class RuntimeCoreMixin:
    def close(self):
        if self._simulation_executor is not None and self._owns_executor:
            self._simulation_executor.shutdown(wait=True)
        elif self._simulation_jobs:
            wait(list(self._simulation_jobs.values()))
        if self._owns_client:
            self.client.close()

    def set_case(self, case_key, run_id=None):
        case_key = _component(case_key, "case key")
        run_id = _component(run_id, "run ID")
        if (case_key, run_id) != (self.case_key, self.run_id):
            self._local_self_results = {}
            self._recent_alpha_details = {}
            self._prefilter_batch = None
            self._prefilter_cache = {}
        self.case_key, self.run_id = case_key, run_id
        self.case_root = self.root / "cases" / self.case_key
        self.run_root = self.case_root / "sessions" / self.run_id
        self.run_root.mkdir(parents=True, exist_ok=True)
        return {"case_key": self.case_key, "run_id": self.run_id,
                "case_root": str(self.case_root), "run_root": str(self.run_root)}

    def _require_case(self):
        if self.run_root is None:
            raise PlatformError("research case has not been selected")
        return self.run_root

    def _request(self, method, path, **kwargs):
        for attempt in range(3):
            try:
                response = self.client.request(method, path, **kwargs)
            except PlatformError:
                raise
            except Exception as exc:
                raise PlatformError(f"platform request failed: {type(exc).__name__}") from exc
            if not isinstance(getattr(response, "status_code", None), int):
                raise PlatformError("platform returned an unreadable HTTP response")
            if response.status_code == 429 and method in {"GET", "OPTIONS"} and attempt < 2:
                try:
                    delay = max(0.1, min(30.0, float(response.headers.get("Retry-After", 3))))
                except (TypeError, ValueError):
                    delay = 3.0
                time.sleep(delay)
                continue
            if not 200 <= response.status_code < 300:
                raise PlatformError(f"platform request returned HTTP {response.status_code}")
            return response

    @staticmethod
    def _json(response):
        try:
            return response.json()
        except (ValueError, TypeError) as exc:
            raise PlatformError("platform response is not readable JSON") from exc

    def _paginate(self, path, params):
        rows, offset, total, identifiers = [], 0, None, set()
        while offset <= 100000:
            page = self._json(self._request("GET", path, params={**params, "limit": 50, "offset": offset}))
            if not isinstance(page, dict) or not isinstance(page.get("results"), list):
                raise PlatformError("platform catalog page is unreadable")
            count = page.get("count")
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                raise PlatformError("platform catalog count is unavailable")
            if total is None:
                total = count
            if count != total:
                raise PlatformError("platform catalog changed during pagination")
            current = page["results"]
            if not current and offset < total:
                raise PlatformError("platform catalog is incomplete")
            if any(not isinstance(row, dict) or not isinstance(row.get("id"), str)
                   or not row["id"] for row in current):
                raise PlatformError("platform catalog contains invalid records")
            page_ids = {row["id"] for row in current}
            if len(page_ids) != len(current) or page_ids.intersection(identifiers):
                raise PlatformError("platform catalog contains duplicate records")
            identifiers.update(page_ids)
            rows.extend(current)
            offset += len(current)
            if offset == total:
                return rows
            if offset > total:
                raise PlatformError("platform catalog contains too many rows")
        raise PlatformError("platform catalog exceeds pagination limit")

    @staticmethod
    def _scope(params):
        region = _component(params.get("region"), "region")
        universe = _component(params.get("universe"), "universe")
        delay = params.get("delay")
        instrument = params.get("instrument_type", "EQUITY")
        if type(delay) is not int or delay not in (0, 1) or instrument != "EQUITY":
            raise PlatformError("exact EQUITY Region, Universe and Delay are required")
        return {"instrumentType": instrument, "region": region,
                "universe": universe, "delay": delay}

    def _batch_paths(self, batch_id, label, case_key=None, run_id=None):
        if case_key is not None or run_id is not None:
            self.set_case(case_key or self.case_key, run_id or self.run_id)
        root = self._require_case()
        if not isinstance(batch_id, str) or not re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{8}", batch_id):
            raise PlatformError("invalid batch ID")
        if not isinstance(label, str) or not re.fullmatch(r"(?:production|super|probe_[1-9][0-9]*)", label):
            raise PlatformError("invalid batch label")
        folder = root / "batches"
        stem = f"{batch_id}_{label}"
        output = folder / f"{stem}.json"
        return {"request": folder / f"{stem}.request.json", "output": output,
                "receipt": output.with_suffix(".admission.json"),
                "progress": folder / f"{stem}.progress.json",
                "post_started": folder / f"{stem}.post_started.json"}

    @staticmethod
    def _load(path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PlatformError(f"local evidence is unavailable: {path.name}") from exc

    def _metadata(self, paths):
        progress = self._load(paths["progress"])
        return {"case_key": self.case_key, "run_id": self.run_id,
                "field_cache_root": str(self._snapshot_root / "data_fields"),
                "output": str(paths["output"]), "progress": str(paths["progress"]),
                "resume_url": progress.get("resume_url"), "status": progress.get("status")}

    @staticmethod
    def _simulation_path(value):
        if not isinstance(value, str):
            raise PlatformError("invalid simulation recovery location")
        parsed = urlsplit(value)
        if parsed.scheme or parsed.netloc:
            if (parsed.scheme != "https" or parsed.hostname != "api.worldquantbrain.com"
                    or parsed.port not in (None, 443) or parsed.username or parsed.password
                    or parsed.query or parsed.fragment):
                raise PlatformError("invalid simulation recovery origin")
            value = parsed.path
        if not re.fullmatch(r"/simulations/[A-Za-z0-9_-]+", value):
            raise PlatformError("invalid simulation recovery location")
        return value

    def _poll(self, location):
        path = self._simulation_path(location)
        deadline = time.monotonic() + self.poll_timeout
        while time.monotonic() < deadline:
            response = self._request("GET", path)
            try:
                data = self._json(response)
            except PlatformError:
                if response.status_code not in (202, 204) and not response.headers.get("Retry-After"):
                    raise
                data = {}
            if data is None and (response.status_code in (202, 204) or response.headers.get("Retry-After")):
                data = {}
            if not isinstance(data, dict):
                raise PlatformError("simulation status is unreadable")
            status = str(data.get("status") or "").upper()
            if status in {"ERROR", "FAIL", "FAILED", "CANCELLED", "CANCELED", "REJECTED", "KILLED"}:
                raise PlatformError(f"simulation terminated with status {status}")
            if data.get("alpha") or data.get("children"):
                return data
            try:
                wait = max(0.1, min(30.0, float(response.headers.get("Retry-After", 2))))
            except (TypeError, ValueError):
                wait = 2.0
            time.sleep(wait)
        raise PlatformError("simulation polling timed out; recover the saved location")

    def _finish(self, request, paths, progress):
        data = self._poll(progress["resume_url"])
        variants = request["variants"]
        if len(variants) == 1:
            ids = [data.get("alpha")]
        else:
            children = data.get("children")
            if not isinstance(children, list) or len(children) != len(variants):
                raise PlatformError("simulation children are incomplete; recovery required")
            ids = []
            for child in children:
                location = child.get("location") or child.get("id") if isinstance(child, dict) else child
                if isinstance(location, str) and not location.startswith(("/", "https://")):
                    location = "/simulations/" + location
                ids.append(self._poll(location).get("alpha"))
        if any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value) for value in ids) or len(set(ids)) != len(ids):
            raise PlatformError("simulation Alpha IDs are incomplete; recovery required")
        rows = []
        for variant, alpha_id in zip(variants, ids):
            details = self._json(self._request("GET", "/alphas/" + alpha_id))
            if not isinstance(details, dict) or details.get("id") != alpha_id:
                raise PlatformError("simulation Alpha readback is unavailable")
            if request.get("type") == "SUPER":
                selected = details.get("selection")
                combined = details.get("combo")
                actual_settings = details.get("settings")
                expected_settings = self._platform_settings(request["settings"])
                if (details.get("type") != "SUPER"
                        or not isinstance(selected, dict)
                        or selected.get("code") != variant["selection"]
                        or not isinstance(combined, dict)
                        or combined.get("code") != variant["combo"]
                        or not isinstance(actual_settings, dict)
                        or any(actual_settings.get(key) != value
                               for key, value in expected_settings.items())):
                    raise PlatformError("Super Alpha readback does not match intent")
                rows.append({"name": variant.get("name"),
                             "selection": variant["selection"], "combo": variant["combo"],
                             "alpha_id": alpha_id, "success": True,
                             "is": details.get("is"), "details": details})
            else:
                rows.append({"name": variant.get("name"), "expression": variant["expression"],
                             "alpha_id": alpha_id, "success": True, "is": details.get("is"),
                             "details": details})
        regular = request.get("type") != "SUPER"
        tag_enabled = regular and request.get("canary_no_tags") is not True
        if tag_enabled:
            tags = research_tags(request)
            for row in rows:
                row["research_tags"] = {"status": "planned", "tags": tags}
                atomic_write_json(self._tag_plan_path(row["alpha_id"]), {
                    "alpha_id": row["alpha_id"], "tags": tags,
                    "family": request.get("type", "REGULAR"),
                    "request_ref": str(paths["request"]),
                    "request_sha256": progress["request_sha256"],
                })
        atomic_write_json(paths["output"], rows)
        if regular:
            self._record_platform_backtest(request)
        progress["output_sha256"] = hashlib.sha256(paths["output"].read_bytes()).hexdigest()
        progress["status"] = "COMPLETE"
        atomic_write_json(paths["progress"], progress)
        if tag_enabled:
            self._apply_completed_tags(rows, progress["request_sha256"])
        return {"results": rows, "runner": self._metadata(paths)}

    def dispatch(self, command, params):
        if command == "readonly_probe_datasets":
            return self.readonly_probe_datasets(params)
        if command == "check_simulation_cache":
            return self.check_simulation_cache(params)
        if command == "sync_backtest_cache":
            return self.sync_backtest_cache()
        if command == "tag_alpha":
            return self.tag_alpha(params)
        if command == "set_case":
            return self.set_case(params.get("case_key"), params.get("run_id"))
        if command == "validate_simulation_settings":
            return self.validate_simulation_settings(params.get("settings"))
        if command in {"get_datasets", "get_datafields", "get_operators"}:
            with catalog_stage("CATALOG_LOCK"):
                with SingleWriterLock(self._snapshot_root / ".catalog.lock"):
                    return self._catalog(command, params)
        if command == "get_platform_setting_options":
            return self._setting_options(include_schema=params.get("include_schema") is True)
        if command == "get_simulation_settings_schema":
            return self._settings_schema()
        if command == "get_dataset_details":
            if self.manual_catalog_only:
                return self._dataset_detail(params)
            return self._json(self._request("GET", "/data-sets/" + _component(params.get("dataset_id"), "Dataset ID")))
        if command == "simulation_slots":
            return self.simulation_slots()
        if command == "enqueue_regular_batch":
            return self.enqueue_regular_batch(params)
        if command == "collect_simulation_job":
            return self.collect_simulation_job(params)
        if command == "simulate_batch":
            return self.run_simulation_batch(params)
        if command == "simulate_canary_once":
            return self.run_canary_simulation(params)
        if command == "simulate_super":
            return self.run_super_simulation(params)
        if command == "resume_simulation_batch":
            return self.resume_simulation_batch(params)
        if command == "check_local_self_correlation":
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
            result = self._local_self_correlation(alpha_id, params.get("self_corr_max"), cache=cache)
            self._local_self_results[alpha_id] = result
            return result
        if command == "check_correlation":
            alpha_id = _component(params.get("alpha_id"), "Alpha ID")
            if (params.get("batch_id") is not None and
                    _component(params["batch_id"], "batch ID") != self._prefilter_batch):
                raise PlatformError("platform correlation belongs to a different batch")
            # Independent gateway-side ordering guard: refresh details and
            # require all readable RA checks to be terminal PASS before PC/SC.
            details = self._json(self._request("GET", f"/alphas/{alpha_id}"))
            if not isinstance(details, dict) or details.get("id") != alpha_id:
                raise PlatformError("Alpha details are unavailable for correlation")
            if ra_correlation_check_state(details) != "pass":
                raise PlatformError("PC/SC correlation is forbidden until RA checks all PASS")
            local = self._local_self_results.get(alpha_id)
            if local_self_correlation_state(local, params.get("self_corr_max")) != "pass":
                raise PlatformError(
                    "PC/SC correlation is forbidden until local self-correlation is complete and PASS")
            self._recent_alpha_details[alpha_id] = details
            cache = self._prefilter_cache if params.get("batch_id") is not None else None
            return self._correlations(alpha_id, params.get("contender_ids"), cache=cache)
        if command == "get_user_alphas":
            allowed = {key: params[key] for key in ("stage", "limit", "offset", "order") if key in params}
            return self._json(self._request("GET", "/users/self/alphas", params=allowed))
        if command in {"get_alpha_details", "get_alpha_pnl", "get_alpha_yearly_stats"}:
            alpha = _component(params.get("alpha_id"), "Alpha ID")
            suffix = {"get_alpha_details": "", "get_alpha_pnl": "/recordsets/pnl",
                      "get_alpha_yearly_stats": "/recordsets/yearly-stats"}[command]
            return self._json(self._request("GET", f"/alphas/{alpha}{suffix}"))
        if command == "audit_alphas":
            return self.audit_alphas(params)
        raise PlatformError(f"unsupported platform command: {command}")
