"""Platform simulation submission, polling and recovery responsibilities for the shared BRAIN PlatformRuntime."""
from datetime import datetime, timezone
import hashlib
import time
from concurrent.futures import Future
from alpha_research.simulation.platform_cache import submission_key
from alpha_research.state.store import atomic_write_json, file_sha256
from alpha_research.state.operation_lock import SubmissionGate
from alpha_research.integrations.brain.common import PlatformError, _component


class SimulationMixin:





    def run_simulation_batch(self, params):
        return self._submit_regular_batch(params, canary=False)

    def run_canary_simulation(self, params):
        # Exactly one expression, and no automatic Alpha metadata writes.
        if (not isinstance(params, dict)
                or set(params) != {"batch_id", "dataset_id", "settings", "variants"}
                or not isinstance(params.get("variants"), list)
                or len(params["variants"]) != 1):
            raise PlatformError("canary requires exactly one variant and explicit settings")
        return self._submit_regular_batch({**params, "label": "production"}, canary=True)

    def _submit_regular_batch(self, params, *, canary, deferred=False):
        paths = self._batch_paths(params.get("batch_id"), params.get("label"))
        request = {"case_key": self.case_key, "run_id": self.run_id,
                   "batch_id": params.get("batch_id"), "label": params.get("label"),
                   "dataset_id": _component(params.get("dataset_id"), "Dataset ID"),
                   "settings": params.get("settings"), "variants": params.get("variants")}
        if params.get("origin_alpha_id") is not None:
            request["origin_alpha_id"] = _component(params["origin_alpha_id"], "origin Alpha ID")
        if canary:
            request["canary_no_tags"] = True
        self.validate_simulation_settings(request["settings"])
        variants = request["variants"]
        if not isinstance(variants, list) or not 1 <= len(variants) <= self.BATCH_LIMIT:
            raise PlatformError("simulation batch requires one to eight variants")
        if (any(not isinstance(row, dict) or not isinstance(row.get("name"), str)
                or not row["name"].strip() or not isinstance(row.get("expression"), str)
                or not row["expression"].strip() for row in variants)
                or len({row["name"].strip() for row in variants}) != len(variants)
                or len({row["expression"].strip() for row in variants}) != len(variants)):
            raise PlatformError("simulation variants must have unique names and expressions")
        if paths["progress"].exists():
            if (paths["output"].exists() and self._load(paths["request"]) == request
                    and self._load(paths["progress"]).get("status") == "COMPLETE"):
                result = self.resume_simulation_batch({"case_key": self.case_key,
                    "run_id": self.run_id, "batch_id": request["batch_id"],
                    "label": request["label"]})
                if not deferred:
                    return result
                job_id = "/".join(request[key] for key in ("case_key", "run_id", "batch_id", "label"))
                if job_id in self._simulation_jobs:
                    raise PlatformError("simulation job already exists")
                future = Future()
                future.set_result(result)
                self._simulation_jobs[job_id] = future
                return {"status": "SUBMITTED", "job_id": job_id, "runner": self._metadata(paths)}
            raise PlatformError("prior simulation may have been submitted; recover without reposting")
        admissions = self._admission(request)
        settings = self._platform_settings(request["settings"])
        receipt = {"dataset": request["dataset_id"], "settings": settings,
                   "variants": variants, "field_admissions": admissions,
                   "created_at": datetime.now(timezone.utc).isoformat()}
        try:
            with SubmissionGate(self._shared_state):
                if paths["progress"].exists() or paths["post_started"].exists():
                    raise PlatformError("prior simulation may have been submitted; recover without reposting")
                # Preserve a recoverable preparation when stopped. The
                # final gated check records STOPPED_BEFORE_SUBMISSION;
                # do not reject on cache or duplicate admission first.
                if not self._stop_signals.exists():
                    payloads = self._simulation_payloads(request)
                    if request.get("type") != "SUPER":
                        self._assert_platform_uncached(payloads)
                    self._assert_no_pending_submission(
                        {submission_key(payload) for payload in payloads}, self._account_namespace())
                atomic_write_json(paths["request"], request)
                atomic_write_json(paths["receipt"], receipt)
                progress = {"status": "PREPARED", "resume_url": None,
                            "request_sha256": hashlib.sha256(paths["request"].read_bytes()).hexdigest(),
                            "receipt_sha256": hashlib.sha256(paths["receipt"].read_bytes()).hexdigest()}
                progress["unsubmitted_proof"] = "submission_gate_v1"
                atomic_write_json(paths["progress"], progress)
            self._wait_and_post(request, paths, progress)
            if deferred:
                return self._enqueue_finish(request, paths, progress)
            return self._finish(request, paths, progress)
        except Exception as exc:
            if isinstance(exc, PlatformError):
                raise
            raise PlatformError(f"simulation is unresolved: {type(exc).__name__}") from exc

    def run_super_simulation(self, params):
        """Run one BRAIN-native Super simulation with the same recovery ledger."""
        paths = self._batch_paths(params.get("batch_id"), "super")
        settings = params.get("settings")
        self.validate_super_settings(settings)
        selection, combo = params.get("selection"), params.get("combo")
        if any(not isinstance(code, str) or not code.strip()
               for code in (selection, combo)):
            raise PlatformError("Super selection and combo expressions are required")
        research = params.get("research")
        if (not isinstance(research, dict) or
                any(not isinstance(research.get(key), str) or
                    not research[key].strip() for key in
                    ("hypothesis", "rationale", "failure_criterion"))):
            raise PlatformError("pre-backtest Super research evidence is incomplete")
        request = {"case_key": self.case_key, "run_id": self.run_id,
                   "batch_id": params["batch_id"], "label": "super",
                   "type": "SUPER", "settings": settings,
                   "variants": [{"name": params.get("name") or "super_candidate",
                                 "selection": selection, "combo": combo}],
                   "research": research}
        if paths["progress"].exists():
            if (paths["output"].exists() and self._load(paths["request"]) == request
                    and self._load(paths["progress"]).get("status") == "COMPLETE"):
                return self.resume_simulation_batch({
                    "case_key": self.case_key, "run_id": self.run_id,
                    "batch_id": request["batch_id"], "label": "super"})
            raise PlatformError("prior Super simulation may have been submitted; recover")
        receipt = {"type": "SUPER", "settings": self._platform_settings(settings),
                   "selection": selection, "combo": combo, "research": research,
                   "created_at": datetime.now(timezone.utc).isoformat()}
        try:
            with SubmissionGate(self._shared_state):
                if paths["progress"].exists() or paths["post_started"].exists():
                    raise PlatformError("prior Super simulation may have been submitted; recover")
                # Preserve a recoverable preparation when stopped. The
                # final gated check records STOPPED_BEFORE_SUBMISSION;
                # do not reject on cache or duplicate admission first.
                if not self._stop_signals.exists():
                    payloads = self._simulation_payloads(request)
                    if request.get("type") != "SUPER":
                        self._assert_platform_uncached(payloads)
                    self._assert_no_pending_submission(
                        {submission_key(payload) for payload in payloads}, self._account_namespace())
                atomic_write_json(paths["request"], request)
                atomic_write_json(paths["receipt"], receipt)
                progress = {"status": "PREPARED", "resume_url": None,
                            "request_sha256": hashlib.sha256(
                                paths["request"].read_bytes()).hexdigest(),
                            "receipt_sha256": hashlib.sha256(
                                paths["receipt"].read_bytes()).hexdigest()}
                progress["unsubmitted_proof"] = "submission_gate_v1"
                atomic_write_json(paths["progress"], progress)
            self._wait_and_post(request, paths, progress)
            return self._finish(request, paths, progress)
        except Exception as exc:
            if isinstance(exc, PlatformError):
                raise
            raise PlatformError(f"Super simulation is unresolved: {type(exc).__name__}") from exc

    def validate_super_settings(self, settings):
        if not isinstance(settings, dict):
            raise PlatformError("Super settings must be an object")
        regular = {key: settings.get(key) for key in
                   ("instrument_type", "region", "universe", "delay", "decay",
                    "neutralization", "truncation", "pasteurization",
                    "unit_handling", "nan_handling", "language",
                    "visualization", "test_period", "max_trade")}
        self.validate_simulation_settings(regular)
        if set(settings) - set(regular) - {
                "selectionHandling", "selectionLimit", "componentActivation"}:
            raise PlatformError("unsupported Super setting cannot be preserved")
        schema = self._settings_schema()
        for key in ("selectionHandling", "componentActivation"):
            rule = schema.get(key)
            choices = rule.get("choices") if isinstance(rule, dict) else None
            allowed = {row.get("value") for row in choices if isinstance(row, dict)} if isinstance(choices, list) else set()
            if settings.get(key) not in allowed:
                raise PlatformError(f"{key} is not a live supported Super setting")
        rule = schema.get("selectionLimit")
        limit = settings.get("selectionLimit")
        if (not isinstance(rule, dict) or type(limit) is not int
                or not isinstance(rule.get("minValue"), (int, float))
                or limit < rule["minValue"]
                or isinstance(rule.get("maxValue"), (int, float))
                and limit > rule["maxValue"]):
            raise PlatformError("selectionLimit is not a live supported Super setting")
        combos = self._setting_options()["instrument_options"]
        if not any(row.get("InstrumentType") == regular["instrument_type"]
                   and row.get("Region") == regular["region"]
                   and row.get("Delay") == regular["delay"]
                   and regular["universe"] in row.get("Universe", [])
                   and regular["neutralization"] in row.get("Neutralization", [])
                   for row in combos):
            raise PlatformError("Super scope is not a live supported combination")
        return {"compatible": True, "entry_point": "native_super_runtime"}

    def _wait_and_post(self, request, paths, progress):
        """Wait outside the submission gate; recheck capacity atomically before POST."""
        deadline = time.monotonic() + self.poll_timeout
        while True:
            with SubmissionGate(self._shared_state):
                latest = self._load(paths["progress"])
                if (latest != progress or paths["post_started"].exists()
                        or file_sha256(paths["request"]) != progress["request_sha256"]
                        or file_sha256(paths["receipt"]) != progress["receipt_sha256"]):
                    raise PlatformError("simulation preparation changed; recover without reposting")
                if self._stop_signals.exists():
                    self._post_prepared(request, paths, progress)
                if self.simulation_slots()["available"] > 0:
                    self._post_prepared(request, paths, progress)
                    return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PlatformError("simulation slot wait timed out; no simulation posted")
            time.sleep(min(1.0, remaining))

    def _post_prepared(self, request, paths, progress):
        """Start a proven-unsubmitted request while holding the submission gate."""
        if paths["post_started"].exists():
            raise PlatformError("simulation may have been submitted; do not repost")
        if self._stop_signals.exists():
            progress["status"] = "STOPPED_BEFORE_SUBMISSION"
            progress["unsubmitted_proof"] = "submission_gate_v1"
            atomic_write_json(paths["progress"], progress)
            raise PlatformError("stop flag is set; no new simulation posted")
        payloads = self._simulation_payloads(request)
        if request.get("type") != "SUPER":
            self._assert_platform_uncached(payloads)
        account = self._account_namespace()
        submission_keys = {submission_key(payload) for payload in payloads}
        pending = self._assert_no_pending_submission(submission_keys, account)
        if pending >= self.SLOT_LIMIT or not self.simulation_slots()["available"]:
            raise PlatformError("all eight simulation slots are occupied; reconcile or wait for a slot")
        atomic_write_json(paths["post_started"], {"request_sha256": progress["request_sha256"],
                                                  "receipt_sha256": progress["receipt_sha256"],
                                                  "account_namespace": account,
                                                  "submission_keys": sorted(submission_keys)})
        progress.pop("unsubmitted_proof", None)
        progress["status"] = "SUBMITTING"
        atomic_write_json(paths["progress"], progress)
        response = self._request("POST", "/simulations", json=payloads[0] if len(payloads) == 1 else payloads)
        location = response.headers.get("Location") or response.headers.get("location")
        if not isinstance(location, str) or not location:
            raise PlatformError("simulation response has no recovery location")
        self._simulation_path(location)
        progress.update({"status": "SUBMITTED", "resume_url": location})
        atomic_write_json(paths["progress"], progress)








    def resume_simulation_batch(self, params):
        paths = self._batch_paths(params.get("batch_id"), params.get("label"),
                                  params.get("case_key"), params.get("run_id"))
        request, progress = self._load(paths["request"]), self._load(paths["progress"])
        if (request.get("case_key") != self.case_key or request.get("run_id") != self.run_id
                or progress.get("request_sha256") != hashlib.sha256(paths["request"].read_bytes()).hexdigest()
                or progress.get("receipt_sha256") != hashlib.sha256(paths["receipt"].read_bytes()).hexdigest()):
            raise PlatformError("simulation recovery evidence changed")
        if progress.get("status") in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
            if progress.get("unsubmitted_proof") != "submission_gate_v1":
                raise PlatformError("simulation may have been submitted; do not repost")
            self._wait_and_post(request, paths, progress)
        if paths["output"].exists() and progress.get("status") == "COMPLETE":
            if progress.get("output_sha256") != hashlib.sha256(paths["output"].read_bytes()).hexdigest():
                raise PlatformError("completed simulation result changed; recovery blocked")
            rows = self._load(paths["output"])
            if request.get("type") != "SUPER" and request.get("canary_no_tags") is not True:
                self._apply_completed_tags(rows, progress["request_sha256"])
            return {"results": rows, "runner": self._metadata(paths)}
        if not progress.get("resume_url"):
            raise PlatformError("simulation may have been submitted but has no recovery location; do not repost")
        return self._finish(request, paths, progress)
