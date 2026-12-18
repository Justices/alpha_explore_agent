"""Bounded submission and receipt collection; never invokes a model."""

import time
from functools import partial
from threading import Lock
from copy import deepcopy
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.progress import write_progress, write_pipeline_progress
from alpha_research.observability import get_logger
from alpha_research.state.store import atomic_write_json, read_json, file_sha256
from alpha_research.workflows.regular.contracts import production_runner_variant
from alpha_research.workflows.regular.field_pipeline.feedback import observed_signal_rows, qualified_feedback_rows
from alpha_research.workflows.regular.intelligence_feedback import attempt_regular_feedback
from alpha_research.workflows.regular.errors import (
    ResearchError, BatchRecoveryRequired,
)
from alpha_research.domain.platform_failures import SIMULATION_FAILURE_MESSAGES
from alpha_research.simulation.budget import SimulationBudgetExceeded
from alpha_research.simulation.queue import SimulationQueue


logger = get_logger(__name__)


class SimulationDispatcher(SimulationQueue):
    def __init__(
        self,
        *,
        groups,
        gateway,
        simulation,
        simulation_cache,
        batches,
        stop_flag,
        slots,
        deferred,
        execution_context=None,
        drain_timeout=1200,
        prefill_groups=1,
        qualification_reader=None,
        submission_lock=None,
    ):
        super().__init__(
            gateway=gateway, stop_flag=stop_flag, slots=slots, deferred=deferred,
            workflow="ppa" if getattr(groups.context, "research_type", None) == "PPA" else "regular",
            drain_timeout=drain_timeout, prefill_groups=prefill_groups,
        )
        self.execution_context = execution_context
        self.submission_lock = submission_lock
        self.groups = groups
        self.simulation = simulation
        self.simulation_cache = simulation_cache
        self.batches = batches
        self._feedback_lock = Lock()
        self._observations = {}
        self._readback_ready = set()
        self._budget_skipped = set()
        self.budget_limited = False
        self._started_at = time.monotonic()
        self._first_dispatch = False
        from alpha_research.workflows.regular.qualification_io import QualificationPrefetch
        self.qualification_io = QualificationPrefetch(
            qualification_reader if deferred else None, capacity=2 * self.slots,
        )

    def _collect_result(self, child, result):
        return self.simulation.collect(child, result)

    def _write_failure(self, child, exc, reason, code):
        atomic_write_json(child / "execution_failure.json", {
            "status": "RECOVERY_REQUIRED", "batch_dir": str(child),
            "reason": SIMULATION_FAILURE_MESSAGES.get(code, reason),
            "exception_type": type(exc).__name__, "recovery_code": code,
        })

    def feedback_snapshot(self):
        """Bounded copy; the producer never owns or blocks a platform reader."""
        with self._feedback_lock:
            rows = [row for group in self._observations.values() for row in group]
            return deepcopy(rows[-24:])

    def remaining_budget(self):
        # The shared coordinator remains the only owner of actual charges.
        read_remaining = getattr(self.simulation, "remaining_budget", None)
        return read_remaining() if callable(read_remaining) else None

    def ready_readbacks(self):
        with self._feedback_lock:
            return frozenset(self._readback_ready)

    def budget_skipped(self):
        with self._feedback_lock:
            return frozenset(self._budget_skipped)

    def remember_budget_skip(self, child):
        with self._feedback_lock:
            self._budget_skipped.add(child)
        self.budget_limited = True

    def _remember_readback(self, child, raw):
        # Publish observations and readiness atomically so an early qualified
        # projection cannot be overwritten by a late raw projection.
        rows = []
        if self.groups.context.field_research_version == 3:
            try:
                intent = self.simulation.intent(child)
                rows = observed_signal_rows(intent, raw, str(child / "simulation_readback.json"))
            except (OSError, ValueError, TypeError, KeyError, ResearchError):
                # Qualification independently verifies the persisted receipt.
                pass
        # Register optional work before exposing readiness so the consumer
        # cannot miss an accepted prefetch and race a duplicate synchronous GET.
        if not self.stopped() and not self._abort.is_set():
            self.qualification_io.offer(child)
        with self._feedback_lock:
            if rows:
                self._observations[str(child)] = rows
                while len(self._observations) > 4:
                    self._observations.pop(next(iter(self._observations)))
            self._readback_ready.add(child)
        if rows:
            self._stage_intelligence_feedback(child)

    def _stage_intelligence_feedback(self, child, gate=None):
        try:
            result = attempt_regular_feedback(child, gate=gate)
            if result["status"] == "RETRY_REQUIRED":
                logger.warning("认知反馈待重试 batch=%s error_type=%s", child.name, result["reason"])
        except Exception as exc:
            # This is optional, reconstructible local knowledge. Never alter
            # a settled Simulation or qualification because a write failed.
            logger.warning("认知反馈待重试 batch=%s error_type=%s", child.name, type(exc).__name__)

    def remember_qualification(self, child, result):
        """Project saved qualification evidence, never promote the current gate."""
        if self.groups.context.field_research_version != 3:
            return
        path = child / "gate.json"
        try:
            gate = result.get("gate")
            if (not isinstance(gate, dict) or path.is_symlink()
                    or read_json(path) != gate):
                return
            digest = file_sha256(path)
            intent = self.simulation.intent(child)
            rows = observed_signal_rows(intent, read_json(child / "simulation_raw.json"),
                                        str(child / "simulation_readback.json"))
            rows = qualified_feedback_rows(rows, gate, str(path), digest)
        except (OSError, ValueError, TypeError, KeyError, ResearchError):
            return
        if rows:
            with self._feedback_lock:
                self._observations[str(child)] = rows
                while len(self._observations) > 4:
                    self._observations.pop(next(iter(self._observations)))
            self._stage_intelligence_feedback(child, gate=gate)

    def restore(self, entry, recovery, *, allow_submit=False):
        """Read original submissions before permitting any new POST or diagnosis."""
        child = self.groups.child(entry["group"])
        return self.restore_original(
            child, partial(recovery.restore_readback, execution_context=self.execution_context),
            allow_submit=allow_submit,
        )

    def enqueue(self, entry):
        path, group = self.groups.load_group(entry)
        child = self.groups.child(entry["group"])
        child_context = self.groups.child_context(entry)
        if not self.groups.can_prepare(entry):
            raise BatchRecoveryRequired(
                "field child has execution evidence; explicit recovery required"
            )
        if self._skip_budget_group(group, child, child_context, entry):
            return False
        slot_started = time.monotonic()
        with self.admission(ready_head=True) as slot_snapshot:
            # A sibling may have consumed the remaining budget during the wait.
            if self.submission_lock is not None and self._skip_budget_group(group, child, child_context, entry):
                return False
            return self._enqueue_admitted(entry, path, group, child, child_context, slot_snapshot, slot_started)

    def _skip_budget_group(self, group, child, child_context, entry):
        remaining = self.remaining_budget()
        if (group.get("group_policy") == "complete_family_v1"
                and remaining is not None and len(group["variants"]) > remaining):
            if self.stopped() or self._abort.is_set():
                raise ResearchError("stopped before evaluating group budget")
            # No intent, POST or budget reservation exists for this group.
            # The task budget cannot increase; preserve the skipped group and
            # continue to check later (potentially smaller) complete families.
            BatchRepository(child).capture_inputs(child_context)
            atomic_write_json(child / "execution_failure.json", {
                "status": "UNSUBMITTED", "reason": "simulation_budget_insufficient_family",
                "remaining": remaining, "required": len(group["variants"]),
                "group_sha256": entry["sha256"],
            })
            self.attempted.add(child)
            self.remember_budget_skip(child)
            write_progress(f"第 {entry['group']} 组完整信号家族超出剩余表达式预算，未提交")
            return True
        return False

    def _enqueue_admitted(self, entry, path, group, child, child_context, slot_snapshot, slot_started):
        ctx = self.groups.context
        write_pipeline_progress("回测槽位已就绪", phase="slot_ready", workflow=self.workflow,
                                metrics={"wait_ms": round((time.monotonic() - slot_started) * 1000, 3),
                                         "queued": self.queued_count, "in_flight": len(self.jobs),
                                         "task_reserved": self.slots,
                                         **({"account_pending": slot_snapshot.get("pending"),
                                             "available": slot_snapshot.get("available")}
                                            if isinstance(slot_snapshot, dict) else {})})
        self.attempted.add(child)
        if self._abort.is_set() or self.stopped():
            raise ResearchError("stopped before preparing simulation group")
        BatchRepository(child).capture_inputs(child_context)
        variants = group["variants"]
        expressions = [item["expression"] for item in variants]
        settings = group["simulation_settings"]
        validation = group["validation"]
        try:
            self.simulation_cache.ensure_uncached(
                expressions,
                ctx.dataset_id,
                ctx.scope,
                settings,
                child,
                label="production simulation",
            )
        except ResearchError:
            # Only a proven VOID draft can be skipped without losing an
            # uncertain submission. A cache/provider failure otherwise pauses.
            if self._proven_rejected(child):
                atomic_write_json(
                    child / "execution_failure.json",
                    {
                        "status": "UNSUBMITTED",
                        "reason": "pre-submission cache admission rejected",
                    },
                )
                write_progress(f"第 {entry['group']} 组回测前去重未通过，未占用槽位")
                return False
            raise
        used_fields = {
            field_id
            for verdict in validation.values()
            for field_id in verdict["fields"]
        }
        proposal = {
            "hypothesis": "\n".join(item["research"]["idea"] for item in variants),
            "failure_criterion": "\n".join(
                item["research"]["failure_criterion"] for item in variants
            ),
            "field_generation_tags": list(
                dict.fromkeys(item["field_id"] for item in variants)
            ),
        }
        prereg = {
            "objective": ctx.objective,
            "dataset_id": ctx.dataset_id,
            "research_type": ctx.research_type,
            "dataset_selection": ctx.dataset_selection,
            "scope": ctx.scope,
            "probe_plan": {"probes": []},
            "fields": [
                row
                for row in ctx.fields
                if isinstance(row, dict) and row.get("id") in used_fields
            ],
            "field_plan_ref": str(path),
            "field_plan_sha256": entry["sha256"],
            "proposal": proposal,
            "variants": variants,
            "simulation_settings": settings,
            "validation": validation,
            "operator_counts": {
                expr: verdict["operator_count"] for expr, verdict in validation.items()
            },
        }
        runner_variants = [
            production_runner_variant(proposal, item, ctx.dataset_id, number)
            for number, item in enumerate(variants, start=1)
        ]
        try:
            if self._abort.is_set() or self.stopped():
                self.batches.void_batch(
                    child, "stopped before preparing submission intent"
                )
                atomic_write_json(
                    child / "execution_failure.json",
                    {
                        "status": "UNSUBMITTED",
                        "reason": "stopped before submission intent",
                    },
                )
                return False
            if not self._first_dispatch:
                self._first_dispatch = True
                write_pipeline_progress("首个表达式组进入回测执行", phase="first_dispatch", workflow=self.workflow,
                                        metrics={"elapsed_ms": round((time.monotonic() - self._started_at) * 1000, 3),
                                                 "expressions": len(variants)})
            result = self.simulation.execute(
                child,
                prereg,
                runner_variants,
                ctx.platform_binding.case_key,
                ctx.platform_binding.run_id,
                deferred=self.deferred,
                execution_context=self.execution_context,
            )
            if not self.deferred:
                self._remember_readback(child, result)
                return True
            if not isinstance(result, dict):
                raise BatchRecoveryRequired("simulation submit receipt is unavailable")
            self._register_handle(result, child)
        except SimulationBudgetExceeded:
            atomic_write_json(child / "execution_failure.json", {
                "status": "UNSUBMITTED", "reason": "simulation_budget_exhausted",
                "batch_dir": str(child),
            })
            raise
        except Exception as exc:
            if self._proven_rejected(child):
                atomic_write_json(
                    child / "execution_failure.json",
                    {
                        "status": "UNSUBMITTED",
                        "reason": "draft explicitly retired before submission",
                    },
                )
                return False
            self.record_failure(child, exc, "deferred submission outcome unresolved")
            if self.is_isolated(exc):
                return False
            raise BatchRecoveryRequired(
                "deferred submission requires recovery"
            ) from exc
        write_progress(
            f"在途回测组 {len(self.jobs)}/{self.slots} · 已提交第 {entry['group']} 组 · {len(variants)} 条表达式"
        )
        return True

    @staticmethod
    def _proven_rejected(child):
        record = read_json(child / "void.json")
        return (
            isinstance(record, dict)
            and record.get("status") == "VOID"
            and not (child / "void.json").is_symlink()
            and not any(
                (child / name).exists() or (child / name).is_symlink()
                for name in (
                    "simulation_intent.json",
                    "simulation_raw.json",
                    "simulation_response.json",
                    "simulation_handle.json",
                    "results.json",
                )
            )
        )

    def drain(self, *, on_progress=None):
        try:
            return super().drain(on_progress=on_progress)
        finally:
            # Never allow a read-only worker to outlive this execution lease.
            self.qualification_io.close()
