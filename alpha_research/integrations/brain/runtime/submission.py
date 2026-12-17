"""SimulationSubmissionService owns its injected platform capabilities."""

from alpha_research.domain.simulation_limits import GROUP_SIZE, MAX_SLOTS
from alpha_research.state.filesystem import LocalFileSystem
from datetime import datetime, timezone
import hashlib
import re
import time
from uuid import uuid4
from alpha_research.simulation.platform_cache import submission_key
from alpha_research.state.store import atomic_write_json, file_sha256
from alpha_research.state.operation_lock import SubmissionGate
from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError, _component
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.integrations.brain.runtime.evidence import (
    read_platform_json,
    simulation_path,
)


class SimulationSubmissionService:
    BATCH_LIMIT = GROUP_SIZE
    SLOT_LIMIT = MAX_SLOTS

    def __init__(
        self,
        *,
        transport,
        workspace,
        identity,
        admission,
        history,
        collector,
        jobs,
        tags,
        capacity,
        shared_state,
        stop_signals,
        poll_timeout,
        task_id=None,
    ):
        self.transport = transport
        self.workspace = workspace
        self.identity = identity
        self.admission = admission
        self.history = history
        self.collector = collector
        self.jobs = jobs
        self.tags = tags
        self.capacity = capacity
        self.shared_state = shared_state
        self.stop_signals = stop_signals
        self.poll_timeout = poll_timeout
        self.task_id = task_id

    def canary(self, params):
        # Exactly one expression, and no automatic Alpha metadata writes.
        if (
            not isinstance(params, dict)
            or set(params) != {"batch_id", "dataset_id", "settings", "variants"}
            or not isinstance(params.get("variants"), list)
            or len(params["variants"]) != 1
        ):
            raise PlatformError(
                "canary requires exactly one variant and explicit settings"
            )
        return self.regular({**params, "label": "production"}, canary=True)

    def regular(self, params, *, canary=False, deferred=False):
        paths = self.workspace.batch_paths(params.get("batch_id"), params.get("label"))
        request = {
            "case_key": self.workspace.case_key,
            "run_id": self.workspace.run_id,
            "batch_id": params.get("batch_id"),
            "label": params.get("label"),
            "dataset_id": _component(params.get("dataset_id"), "Dataset ID"),
            "settings": params.get("settings"),
            "variants": params.get("variants"),
        }
        if params.get("origin_alpha_id") is not None:
            request["origin_alpha_id"] = _component(
                params["origin_alpha_id"], "origin Alpha ID"
            )
        if canary:
            request["canary_no_tags"] = True
        SimulationSettings.validate(request["settings"])
        variants = request["variants"]
        if not isinstance(variants, list) or not 1 <= len(variants) <= self.BATCH_LIMIT:
            raise PlatformError("simulation batch requires one to eight variants")
        if (
            any(
                not isinstance(row, dict)
                or not isinstance(row.get("name"), str)
                or not row["name"].strip()
                or not isinstance(row.get("expression"), str)
                or not row["expression"].strip()
                for row in variants
            )
            or len({row["name"].strip() for row in variants}) != len(variants)
            or len({row["expression"].strip() for row in variants}) != len(variants)
        ):
            raise PlatformError(
                "simulation variants must have unique names and expressions"
            )
        if LocalFileSystem.path(paths["progress"]).exists():
            if (
                LocalFileSystem.path(paths["output"]).exists()
                and read_platform_json(paths["request"]) == request
                and read_platform_json(paths["progress"]).get("status") == "COMPLETE"
            ):
                result = self.resume(
                    {
                        "case_key": self.workspace.case_key,
                        "run_id": self.workspace.run_id,
                        "batch_id": request["batch_id"],
                        "label": request["label"],
                    }
                )
                if not deferred:
                    return result
                return self.jobs.completed(request, result)
            raise PlatformError(
                "prior simulation may have been submitted; recover without reposting"
            )
        admissions = self.admission.admit(request)
        settings = SimulationSettings.to_platform(request["settings"])
        receipt = {
            "dataset": request["dataset_id"],
            "settings": settings,
            "variants": variants,
            "field_admissions": admissions,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            with SubmissionGate(self.shared_state):
                if LocalFileSystem.path(paths["progress"]).exists() or LocalFileSystem.path(paths["post_started"]).exists():
                    raise PlatformError(
                        "prior simulation may have been submitted; recover without reposting"
                    )
                # Preserve a recoverable preparation when stopped. The
                # final gated check records STOPPED_BEFORE_SUBMISSION;
                # do not reject on cache or duplicate admission first.
                if not self.stop_signals.exists():
                    payloads = self.history.payloads(request)
                    if request.get("type") != "SUPER":
                        self.history.assert_uncached(payloads)
                    self.history.assert_no_pending(
                        {submission_key(payload) for payload in payloads},
                        self.identity.namespace(),
                    )
                atomic_write_json(paths["request"], request)
                atomic_write_json(paths["receipt"], receipt)
                progress = {
                    "status": "PREPARED",
                    "resume_url": None,
                    "request_sha256": hashlib.sha256(
                        LocalFileSystem.path(paths["request"]).read_bytes()
                    ).hexdigest(),
                    "receipt_sha256": hashlib.sha256(
                        LocalFileSystem.path(paths["receipt"]).read_bytes()
                    ).hexdigest(),
                }
                progress["unsubmitted_proof"] = "submission_gate_v1"
                atomic_write_json(paths["progress"], progress)
            self._wait_and_post(request, paths, progress)
            if deferred:
                return self.jobs.enqueue(self.collector, request, paths, progress)
            return self.collector.finish(request, paths, progress)
        except Exception as exc:
            if isinstance(exc, PlatformError):
                raise
            raise PlatformError(
                f"simulation is unresolved: {type(exc).__name__}"
            ) from exc

    def super_alpha(self, params):
        """Run one BRAIN-native Super simulation with the same recovery ledger."""
        paths = self.workspace.batch_paths(params.get("batch_id"), "super")
        settings = params.get("settings")
        self.admission.validate_super(settings)
        selection, combo = params.get("selection"), params.get("combo")
        if any(
            not isinstance(code, str) or not code.strip() for code in (selection, combo)
        ):
            raise PlatformError("Super selection and combo expressions are required")
        research = params.get("research")
        if not isinstance(research, dict) or any(
            not isinstance(research.get(key), str) or not research[key].strip()
            for key in ("hypothesis", "rationale", "failure_criterion")
        ):
            raise PlatformError("pre-backtest Super research evidence is incomplete")
        request = {
            "case_key": self.workspace.case_key,
            "run_id": self.workspace.run_id,
            "batch_id": params["batch_id"],
            "label": "super",
            "type": "SUPER",
            "settings": settings,
            "variants": [
                {
                    "name": params.get("name") or "super_candidate",
                    "selection": selection,
                    "combo": combo,
                }
            ],
            "research": research,
        }
        if LocalFileSystem.path(paths["progress"]).exists():
            if (
                LocalFileSystem.path(paths["output"]).exists()
                and read_platform_json(paths["request"]) == request
                and read_platform_json(paths["progress"]).get("status") == "COMPLETE"
            ):
                return self.resume(
                    {
                        "case_key": self.workspace.case_key,
                        "run_id": self.workspace.run_id,
                        "batch_id": request["batch_id"],
                        "label": "super",
                    }
                )
            raise PlatformError(
                "prior Super simulation may have been submitted; recover"
            )
        receipt = {
            "type": "SUPER",
            "settings": SimulationSettings.to_platform(settings),
            "selection": selection,
            "combo": combo,
            "research": research,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            with SubmissionGate(self.shared_state):
                if LocalFileSystem.path(paths["progress"]).exists() or LocalFileSystem.path(paths["post_started"]).exists():
                    raise PlatformError(
                        "prior Super simulation may have been submitted; recover"
                    )
                # Preserve a recoverable preparation when stopped. The
                # final gated check records STOPPED_BEFORE_SUBMISSION;
                # do not reject on cache or duplicate admission first.
                if not self.stop_signals.exists():
                    payloads = self.history.payloads(request)
                    if request.get("type") != "SUPER":
                        self.history.assert_uncached(payloads)
                    self.history.assert_no_pending(
                        {submission_key(payload) for payload in payloads},
                        self.identity.namespace(),
                    )
                atomic_write_json(paths["request"], request)
                atomic_write_json(paths["receipt"], receipt)
                progress = {
                    "status": "PREPARED",
                    "resume_url": None,
                    "request_sha256": hashlib.sha256(
                        LocalFileSystem.path(paths["request"]).read_bytes()
                    ).hexdigest(),
                    "receipt_sha256": hashlib.sha256(
                        LocalFileSystem.path(paths["receipt"]).read_bytes()
                    ).hexdigest(),
                }
                progress["unsubmitted_proof"] = "submission_gate_v1"
                atomic_write_json(paths["progress"], progress)
            self._wait_and_post(request, paths, progress)
            return self.collector.finish(request, paths, progress)
        except Exception as exc:
            if isinstance(exc, PlatformError):
                raise
            raise PlatformError(
                f"Super simulation is unresolved: {type(exc).__name__}"
            ) from exc

    def _wait_and_post(self, request, paths, progress):
        """Wait outside the submission gate; recheck capacity atomically before POST."""
        deadline = time.monotonic() + self.poll_timeout
        while True:
            with SubmissionGate(self.shared_state):
                latest = read_platform_json(paths["progress"])
                if latest == progress:
                    self._clear_unsubmitted_marker(paths, progress)
                if (
                    latest != progress
                    or LocalFileSystem.path(paths["post_started"]).exists()
                    or file_sha256(paths["request"]) != progress["request_sha256"]
                    or file_sha256(paths["receipt"]) != progress["receipt_sha256"]
                ):
                    raise PlatformError(
                        "simulation preparation changed; recover without reposting"
                    )
                if self.stop_signals.exists():
                    self._post_prepared(request, paths, progress)
                if self.capacity.snapshot()["available"] > 0:
                    self._post_prepared(request, paths, progress)
                    return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PlatformError(
                    "simulation slot wait timed out; no simulation posted"
                )
            time.sleep(min(1.0, remaining))

    def _post_prepared(self, request, paths, progress):
        """Start a proven-unsubmitted request while holding the submission gate."""
        if LocalFileSystem.path(paths["post_started"]).exists():
            raise PlatformError("simulation may have been submitted; do not repost")
        if self.stop_signals.exists():
            progress["status"] = "STOPPED_BEFORE_SUBMISSION"
            progress["unsubmitted_proof"] = "submission_gate_v1"
            atomic_write_json(paths["progress"], progress)
            raise PlatformError("stop flag is set; no new simulation posted")
        payloads = self.history.payloads(request)
        if request.get("type") != "SUPER":
            self.history.assert_uncached(payloads)
        account = self.identity.namespace()
        submission_keys = {submission_key(payload) for payload in payloads}
        pending = self.history.assert_no_pending(submission_keys, account)
        if pending >= self.SLOT_LIMIT or not self.capacity.snapshot()["available"]:
            raise PlatformError(
                "all eight simulation slots are occupied; reconcile or wait for a slot"
            )
        # All admission and capacity checks above passed under the gate.
        admission_ready_at = datetime.now(timezone.utc).isoformat()
        attempt_id = uuid4().hex
        atomic_write_json(
            paths["post_started"],
            {
                "submission_attempt_id": attempt_id,
                "post_started_at": datetime.now(timezone.utc).isoformat(),
                "admission_ready_at": admission_ready_at,
                "request_sha256": progress["request_sha256"],
                "receipt_sha256": progress["receipt_sha256"],
                "account_namespace": account,
                "submission_keys": sorted(submission_keys),
                **({"task_id": self.task_id} if self.task_id is not None else {}),
            },
        )
        progress.pop("unsubmitted_proof", None)
        progress.pop("unsubmitted_proof_sha256", None)
        progress["submission_attempt_id"] = attempt_id
        # A proven-unsubmitted retry is a new attempt, not the previous receipt.
        progress.pop("receipt_recorded_at", None)
        progress.pop("capacity_completed_at", None)
        progress.pop("terminal_capacity_observed_at", None)
        progress.pop("terminal_capacity_evidence_sha256", None)
        progress["status"] = "SUBMITTING"
        atomic_write_json(paths["progress"], progress)
        try:
            response = self.transport.request(
                "POST", "/simulations", json=payloads[0] if len(payloads) == 1 else payloads,
                retry_stop=self.stop_signals.exists,
            )
        except PlatformError as exc:
            if isinstance(exc, PlatformNetworkError) and exc.code == "CONNECTION_UNAVAILABLE":
                # Record the typed transport proof before releasing occupancy.
                # A crash between these writes remains recoverable under the gate.
                proof_path = self._connect_proof_path(paths, progress)
                atomic_write_json(proof_path, {
                    "proof": "connect_timeout_v1",
                    "marker": read_platform_json(paths["post_started"]),
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                })
                self._checkpoint_unsubmitted(paths, progress, proof_path)
                raise
            # Only fixed exception categories are retained, never remote error
            # bodies, credentials, URLs or request headers. This is not proof
            # that the server rejected the POST, so keep its occupancy intact.
            kind = type(exc.__cause__).__name__
            allowed = {"TimeoutError", "ConnectionError", "ConnectTimeout",
                       "ReadTimeout", "Timeout", "SSLError", "ProxyError"}
            progress["last_failure"] = {
                "operation": "POST_SIMULATIONS", "kind": kind if kind in allowed else "PlatformError",
                "outcome": "UNKNOWN",
            }
            atomic_write_json(paths["progress"], progress)
            if kind in allowed:
                raise PlatformNetworkError("SIMULATION_OUTCOME_UNKNOWN") from exc
            raise
        location = response.headers.get("Location") or response.headers.get("location")
        if not isinstance(location, str) or not location:
            raise PlatformNetworkError("SIMULATION_OUTCOME_UNKNOWN")
        simulation_path(location)
        progress.update({"status": "SUBMITTED", "resume_url": location,
                         "receipt_recorded_at": datetime.now(timezone.utc).isoformat()})
        atomic_write_json(paths["progress"], progress)

    @staticmethod
    def _connect_proof_path(paths, progress):
        attempt_id = progress.get("submission_attempt_id")
        if not isinstance(attempt_id, str) or not re.fullmatch(r"[0-9a-f]{32}", attempt_id):
            return None
        return LocalFileSystem.path(paths["progress"]).with_suffix(f".{attempt_id}.unsubmitted.json")

    def _validate_connect_proof(self, paths, progress, *, checkpointed):
        marker = LocalFileSystem.path(paths["post_started"])
        proof_path = self._connect_proof_path(paths, progress)
        if proof_path is None or not proof_path.is_file() or proof_path.is_symlink():
            raise PlatformError("unsubmitted connection proof is missing; recovery blocked")
        proof = read_platform_json(proof_path)
        if not isinstance(proof, dict):
            raise PlatformError("unsubmitted connection proof is unreadable; recovery blocked")
        saved = proof.get("marker")
        if (progress.get("status") != ("STOPPED_BEFORE_SUBMISSION" if checkpointed else "SUBMITTING")
                or proof.get("proof") != "connect_timeout_v1"
                or not isinstance(saved, dict)
                or any(saved.get(key) != progress.get(key) for key in (
                    "submission_attempt_id", "request_sha256", "receipt_sha256"))
                or (checkpointed and file_sha256(proof_path) != progress.get("unsubmitted_proof_sha256"))
                or (not checkpointed and not marker.exists())
                or (marker.exists() and read_platform_json(marker) != saved)
                or file_sha256(paths["request"]) != progress["request_sha256"]
                or file_sha256(paths["receipt"]) != progress["receipt_sha256"]):
            raise PlatformError("unsubmitted connection proof changed; recovery blocked")

    def _checkpoint_unsubmitted(self, paths, progress, proof_path):
        progress.update(status="STOPPED_BEFORE_SUBMISSION", unsubmitted_proof="connect_timeout_v1",
                        unsubmitted_proof_sha256=file_sha256(proof_path))
        progress["last_failure"] = {
            "operation": "POST_SIMULATIONS", "kind": "ConnectTimeout", "outcome": "NOT_SUBMITTED",
        }
        atomic_write_json(paths["progress"], progress)
        self._clear_unsubmitted_marker(paths, progress)

    def _clear_unsubmitted_marker(self, paths, progress):
        if progress.get("unsubmitted_proof") != "connect_timeout_v1":
            return
        # Validate the archived evidence even after occupancy was released.
        self._validate_connect_proof(paths, progress, checkpointed=True)
        marker = LocalFileSystem.path(paths["post_started"])
        if marker.exists():
            marker.unlink()

    def _reconcile_connect_proof(self, paths, progress):
        proof_path = self._connect_proof_path(paths, progress)
        if progress.get("status") != "SUBMITTING" or proof_path is None or not proof_path.exists():
            return
        with SubmissionGate(self.shared_state):
            if read_platform_json(paths["progress"]) != progress:
                raise PlatformError("simulation preparation changed; recover without reposting")
            # A crash after writing proof but before its progress checkpoint is
            # safe only when proof and the current POST marker share an attempt.
            self._validate_connect_proof(paths, progress, checkpointed=False)
            self._checkpoint_unsubmitted(paths, progress, proof_path)

    def resume(self, params, *, deferred=False):
        allow_submit = params.get("allow_submit", False) if deferred else True
        if type(allow_submit) is not bool:
            raise PlatformError("allow_submit must be a boolean")
        paths = self.workspace.batch_paths(
            params.get("batch_id"),
            params.get("label"),
            params.get("case_key"),
            params.get("run_id"),
        )
        request, progress = (
            read_platform_json(paths["request"]),
            read_platform_json(paths["progress"]),
        )
        if (
            request.get("case_key") != self.workspace.case_key
            or request.get("run_id") != self.workspace.run_id
            or progress.get("request_sha256")
            != hashlib.sha256(LocalFileSystem.path(paths["request"]).read_bytes()).hexdigest()
            or progress.get("receipt_sha256")
            != hashlib.sha256(LocalFileSystem.path(paths["receipt"]).read_bytes()).hexdigest()
        ):
            raise PlatformError("simulation recovery evidence changed")
        if deferred and request.get("type") == "SUPER":
            raise PlatformError("native Super recovery does not use the Regular queue")
        self._reconcile_connect_proof(paths, progress)
        if progress.get("status") in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
            if progress.get("unsubmitted_proof") not in {"submission_gate_v1", "connect_timeout_v1"}:
                raise PlatformError("simulation may have been submitted; do not repost")
            if deferred:
                with SubmissionGate(self.shared_state):
                    if read_platform_json(paths["progress"]) != progress:
                        raise PlatformError("simulation preparation changed; recover without reposting")
                    self._clear_unsubmitted_marker(paths, progress)
                    if LocalFileSystem.path(paths["post_started"]).exists():
                        raise PlatformError("simulation may have been submitted; do not repost")
                if not allow_submit:
                    return {"status": "UNSUBMITTED", "runner": self.workspace.metadata(paths)}
                return self.jobs.enqueue(
                    self.collector, request, paths, progress,
                    before_start=lambda: self._wait_and_post(request, paths, progress),
                )
            self._wait_and_post(request, paths, progress)
        if LocalFileSystem.path(paths["output"]).exists() and progress.get("status") == "COMPLETE":
            if (
                progress.get("output_sha256")
                != hashlib.sha256(LocalFileSystem.path(paths["output"]).read_bytes()).hexdigest()
            ):
                raise PlatformError(
                    "completed simulation result changed; recovery blocked"
                )
            rows = read_platform_json(paths["output"])
            if (
                request.get("type") != "SUPER"
                and request.get("canary_no_tags") is not True
            ):
                self.tags.apply_completed(rows, progress["request_sha256"])
            result = {"results": rows, "runner": self.workspace.metadata(paths)}
            return self.jobs.completed(request, result) if deferred else result
        if not progress.get("resume_url"):
            raise PlatformNetworkError("SIMULATION_OUTCOME_UNKNOWN")
        if deferred:
            return self.jobs.enqueue(self.collector, request, paths, progress)
        return self.collector.finish(request, paths, progress)
