"""Dispatch one admitted task through explicitly bound platform services."""

from dataclasses import dataclass
import json
from threading import Condition, Lock, RLock

from alpha_research.integrations.brain.common import PlatformError, _component
from alpha_research.integrations.brain.catalog_error_codes import catalog_stage
from alpha_research.simulation.ports import CaseBinding
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.integrations.brain.runtime.qualification_jobs import (
    QualificationReadJobs, QUALIFICATION_READ_OPERATIONS,
    BEGIN_QUALIFICATION_READ, COLLECT_QUALIFICATION_READ, QUALIFICATION_JOB_COMMANDS,
)
from alpha_research.observability import get_logger, log_context, failure_detail
from alpha_research.integrations.brain.runtime.observations import RuntimeObservations, observation_scope

logger = get_logger(__name__)

# Fixed command vocabulary for diagnostics; unknown caller text is not logged.
_LOG_COMMANDS = frozenset({
    "simulation_slots", "research_memory_identity", "collect_simulation_job", "readonly_probe_datasets",
    "get_pinned_field_evidence", "research_knowledge_identity",
    "check_simulation_cache", "sync_backtest_cache", "tag_alpha",
    "validate_simulation_settings", "get_datasets", "get_datafields", "get_operators",
    "get_platform_setting_options", "get_simulation_settings_schema", "get_dataset_details",
    "simulate_batch", "enqueue_regular_batch", "enqueue_simulation_resume",
    "simulate_canary_once", "simulate_super", "resume_simulation_batch",
    "check_local_self_correlation", "check_correlation", "audit_alphas",
    "get_user_alphas", "get_alpha_details", "get_alpha_pnl", "get_alpha_yearly_stats",
}) | QUALIFICATION_JOB_COMMANDS


@dataclass(frozen=True)
class CaseServices:
    workspace: object
    catalog: object
    audit: object
    submission: object


class BrainTaskRuntime:
    def __init__(
        self,
        *,
        binding,
        transport,
        history,
        tags,
        jobs,
        capacity,
        case_factory,
        on_close,
        closing,
    ):
        self.binding = binding
        self.transport = transport
        self.history = history
        self.tags = tags
        self.jobs = jobs
        self.qualification_reads = QualificationReadJobs(enabled=bool(binding.slots))
        self.observations = RuntimeObservations() if binding.slots else None
        self.capacity = capacity
        self._case_factory = case_factory
        self._closing = closing
        self._lock = RLock()
        self._idle = Condition(self._lock)
        self._close_lock = Lock()
        self._active_calls = 0
        self._on_close = on_close
        self._cases = {}
        self._closed = False

    def case(self, binding):
        with self._lock:
            if self._closed or self._closing.is_set():
                raise PlatformError("task runtime is closed")
            if binding is not None and not isinstance(binding, CaseBinding):
                raise TypeError("case requires an immutable CaseBinding")
            if binding not in self._cases:
                self._cases[binding] = self._case_factory(binding)
            return self._cases[binding]

    def dispatch(self, command, params):
        with self._idle:
            if self._closed or self._closing.is_set():
                raise PlatformError("task runtime is closed")
            self._active_calls += 1
        try:
            # Bind the account worker to its admitted identity, including when
            # the RPC dispatch runs on the shared executor.
            with (log_context(task_id=getattr(self.binding, "task_id", None),
                              launch_id=getattr(self.binding, "launch_id", None)),
                  observation_scope(self.observations)):
                try:
                    if command in QUALIFICATION_READ_OPERATIONS:
                        return self.qualification_reads.run_sync(self._dispatch, command, params)
                    return self._dispatch(command, params)
                except Exception as exc:
                    operation = command if isinstance(command, str) and command in _LOG_COMMANDS else "UNKNOWN"
                    logger.warning("BRAIN 任务操作未完成 command=%s error=%s",
                                   operation, failure_detail(exc))
                    raise
        finally:
            with self._idle:
                self._active_calls -= 1
                self._idle.notify_all()

    def _dispatch(self, command, params):
        try:
            params = json.loads(json.dumps(params, ensure_ascii=False, allow_nan=False))
        except (TypeError, ValueError) as exc:
            raise PlatformError("platform parameters must be finite JSON") from exc
        # Internal job commands are available only to the already admitted
        # ordinary task. Nested operation names are a fixed positive list.
        if command == BEGIN_QUALIFICATION_READ:
            return self.qualification_reads.start(params, self._dispatch)
        if command == COLLECT_QUALIFICATION_READ:
            return self.qualification_reads.collect(params)
        if command == "research_memory_identity":
            from alpha_research.state.task_workspace import task_identity
            if params:
                raise PlatformError("research memory identity accepts no account claims")
            binding = self.binding
            if (not binding.task_id or not binding.slots
                    or task_identity(binding.state_root.parent)
                    != (binding.shared_state.parent, binding.task_id)):
                return {"task_id": None, "account_namespace": None}
            return {"task_id": binding.task_id,
                    "account_namespace": self.history.identity.namespace()}
        services = self.case(CaseBinding.from_params(params))
        # Transport identity belongs to the binding, not the domain payload.
        payload = {
            key: value
            for key, value in params.items()
            if key not in {"case_key", "run_id"}
        }
        if command == "simulation_slots":
            if payload.get("include_diagnostics") is True:
                return self.capacity.snapshot(include_diagnostics=True)
            return self.capacity.snapshot()
        if command == "collect_simulation_job":
            return self.jobs.collect(payload)
        if command == "research_knowledge_identity":
            if params or not self.binding.task_id or not self.binding.slots:
                raise PlatformError("knowledge identity requires managed admission")
            return services.catalog.knowledge_identity()
        if command == "get_pinned_field_evidence":
            if not self.binding.task_id or not self.binding.slots:
                raise PlatformError("pinned research knowledge requires managed admission")
            with services.catalog.snapshots.lease():
                return services.catalog.pinned_field_partition(payload)
        if command == "readonly_probe_datasets":
            return services.catalog.probe_datasets(payload)
        if command == "check_simulation_cache":
            return self.history.check(payload)
        if command == "sync_backtest_cache":
            return self.history.sync()
        if command == "tag_alpha":
            return self.tags.apply(payload)
        if command == "validate_simulation_settings":
            return SimulationSettings.validate(payload.get("settings"))
        if command in {"get_datasets", "get_datafields", "get_operators"}:
            with (
                catalog_stage("CATALOG_LOCK"),
                services.catalog.snapshots.lease(),
            ):
                return services.catalog.read(command, payload)
        if command == "get_platform_setting_options":
            return services.catalog.setting_options(
                include_schema=payload.get("include_schema") is True
            )
        if command == "get_simulation_settings_schema":
            return services.catalog.settings_schema()
        if command == "get_dataset_details":
            with services.catalog.snapshots.lease():
                return services.catalog.read(command, payload)
        if command in {
            "simulate_batch",
            "enqueue_regular_batch",
            "enqueue_simulation_resume",
            "simulate_canary_once",
            "simulate_super",
            "resume_simulation_batch",
        }:
            if self.binding.slots == 0:
                raise PlatformError(
                    "simulation requires an admitted capacity allocation"
                )
            if command == "enqueue_regular_batch":
                if self.jobs.active_count >= self.binding.slots:
                    raise PlatformError(
                        "collect an active simulation job before enqueueing more"
                    )
                return services.submission.regular(payload, canary=False, deferred=True)
            if command == "enqueue_simulation_resume":
                return services.submission.resume(payload, deferred=True)
            if self.jobs.active_count:
                raise PlatformError(
                    "collect outstanding jobs before synchronous simulation"
                )
            if command == "simulate_batch":
                return services.submission.regular(payload, canary=False)
            if command == "simulate_canary_once":
                return services.submission.canary(payload)
            if command == "simulate_super":
                return services.submission.super_alpha(payload)
            return services.submission.resume(payload)
        if command == "check_local_self_correlation":
            return services.audit.check_local(payload)
        if command == "check_correlation":
            return services.audit.check_platform(payload)
        if command == "audit_alphas":
            return services.audit.audit(payload)
        if command == "get_user_alphas":
            allowed = {
                key: payload[key]
                for key in ("stage", "limit", "offset", "order")
                if key in payload
            }
            return self.transport.json(
                self.transport.request("GET", "/users/self/alphas", params=allowed)
            )
        if command in {"get_alpha_details", "get_alpha_pnl", "get_alpha_yearly_stats"}:
            alpha = _component(payload.get("alpha_id"), "Alpha ID")
            suffix = {
                "get_alpha_details": "",
                "get_alpha_pnl": "/recordsets/pnl",
                "get_alpha_yearly_stats": "/recordsets/yearly-stats",
            }[command]
            return self.transport.json(
                self.transport.request("GET", f"/alphas/{alpha}{suffix}")
            )
        raise PlatformError(f"unsupported platform command: {command}")

    def close(self):
        with self._close_lock:
            with self._idle:
                if self._closed:
                    return
                self._closed = True
                while self._active_calls:
                    self._idle.wait()
            self.qualification_reads.close()
            self.jobs.close()
            self._on_close()
