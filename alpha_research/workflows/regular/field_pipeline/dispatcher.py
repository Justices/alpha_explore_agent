from contextvars import copy_context
"""Bounded submission and receipt collection; never invokes a model."""

import time
from queue import Queue, Empty, Full
from threading import Condition, Event, Thread, Lock
from copy import deepcopy
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.progress import write_progress, write_pipeline_progress
from alpha_research.observability import bind_log_context, get_logger
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.contracts import production_runner_variant
from alpha_research.workflows.regular.field_pipeline.feedback import observed_signal_rows, qualified_feedback_rows
from alpha_research.workflows.regular.intelligence_feedback import attempt_regular_feedback
from alpha_research.workflows.regular.errors import (
    ResearchError, BatchRecoveryRequired, network_recovery_code, recovery_failure_code,
)
from alpha_research.integrations.brain.common import NETWORK_FAILURE_MESSAGES, SIMULATION_FAILURE_MESSAGES
from alpha_research.simulation.budget import SimulationBudget, SimulationBudgetExceeded
from alpha_research.workflows.regular.field_pipeline.common import (
    MAX_SLOTS,
    research_slots, _sha,
)


logger = get_logger(__name__)


class SimulationDispatcher:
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
    ):
        self.deferred = deferred
        self.execution_context = execution_context
        self.groups = groups
        self.workflow = "ppa" if getattr(groups.context, "research_type", None) == "PPA" else "regular"
        self.gateway = gateway
        self.simulation = simulation
        self.simulation_cache = simulation_cache
        self.batches = batches
        self.stop_flag = stop_flag
        self.slots = research_slots(slots)
        self.drain_timeout = drain_timeout
        self.jobs = {}
        self.failed = []
        self.attempted = set()
        self.failure_codes = {}
        self._queue = Queue(maxsize=2 * self.slots)
        self.prefill_groups = max(1, min(prefill_groups, self._queue.maxsize))
        self._inventory_changed = Event()
        self._capacity_condition = Condition()
        self._capacity_requested = 0
        self._capacity_confirmed = 0
        self._producer_done = Event()
        self._abort = Event()
        self._consumer = None
        self._consumer_error = None
        self._recovery_error = None
        self.generation_complete = False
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
        write_pipeline_progress(f"回测流水线 · {'并行生产消费' if deferred else '分阶段执行'}",
                                phase="pipeline_mode", workflow=self.workflow,
                                metrics={"deferred": int(deferred), "task_reserved": self.slots,
                                         "queue_capacity": self._queue.maxsize})

    def feedback_snapshot(self):
        """Bounded copy; the producer never owns or blocks a platform reader."""
        with self._feedback_lock:
            rows = [row for group in self._observations.values() for row in group]
            return deepcopy(rows[-24:])

    def remaining_budget(self):
        # The existing ledger remains the only authority for actual charges.
        budget = getattr(getattr(self.simulation, "coordinator", None), "budget", None)
        if not isinstance(budget, SimulationBudget):
            return None
        return budget.snapshot()["remaining"]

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
            digest = _sha(path)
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

    def stopped(self):
        return bool(self.stop_flag and self.stop_flag.exists())

    @property
    def queued_count(self):
        return self._queue.qsize()

    @staticmethod
    def _blocking_error(*errors):
        """Integrity failures and outages must dominate isolated network jobs."""
        def priority(error):
            code = network_recovery_code(error)
            if code is None:
                return 0
            if code in {"CONNECTION_UNAVAILABLE", "NETWORK_READ_UNAVAILABLE"}:
                return 1
            return 2
        return min((error for error in errors if error is not None),
                   key=priority, default=None)

    def publish(self, entries, *, final=False):
        for entry in entries:
            while True:
                self._check_consumer()
                if self.stopped():
                    raise ResearchError("stopped while publishing simulation groups")
                try:
                    self._queue.put(dict(entry), timeout=0.2)
                    if self._queue.qsize() >= self.prefill_groups:
                        self._start_consumer()
                    break
                except Full:
                    continue
        self._check_consumer()
        if final:
            self.generation_complete = True
            self._producer_done.set()
            if not self._queue.empty():
                self._start_consumer()

    def wait_for_refill(self):
        """Produce at the low watermark, independently of any particular job."""
        started = time.monotonic()
        paused = False
        while True:
            self._check_consumer()
            if self.stopped() or self._abort.is_set():
                raise ResearchError("stopped before replenishing expression inventory")
            if self._consumer is None or self._queue.qsize() <= self.slots:
                if self.failed and not self.jobs:
                    # Known unknown POSTs still own slots. Do not spend model
                    # calls preloading a queue that cannot legally dispatch.
                    if self._consumer is None:
                        self.wait_slot()
                    else:
                        self._await_capacity_confirmation()
                if paused:
                    write_pipeline_progress("队列低水位恢复生产", phase="queue_backpressure",
                                            workflow=self.workflow,
                                            metrics={"wait_ms": round((time.monotonic() - started) * 1000, 3),
                                                     "queued": self.queued_count})
                return
            paused = True
            self._inventory_changed.wait(0.2)
            self._inventory_changed.clear()

    def _await_capacity_confirmation(self):
        with self._capacity_condition:
            self._capacity_requested += 1
            request = self._capacity_requested
        while True:
            self._check_consumer()
            if self.stopped() or self._abort.is_set():
                raise ResearchError("stopped while checking replenishment capacity")
            with self._capacity_condition:
                if self._capacity_confirmed >= request:
                    return
                if not self._consumer.is_alive():
                    raise BatchRecoveryRequired("simulation consumer exited before capacity confirmation")
                self._capacity_condition.wait(0.2)

    def _confirm_capacity(self):
        """Only the consumer may touch slots/readers after dispatch starts."""
        with self._capacity_condition:
            request = self._capacity_requested
            if request <= self._capacity_confirmed:
                return
        if self.failed and not self.jobs:
            self.wait_slot()
        with self._capacity_condition:
            self._capacity_confirmed = request
            self._capacity_condition.notify_all()

    def _check_consumer(self):
        if isinstance(self._consumer_error, SimulationBudgetExceeded) and not self.failed:
            raise self._consumer_error
        if self._consumer_error is not None or (self.failed and not self.is_isolated(self._recovery_error)):
            raise BatchRecoveryRequired(
                "simulation consumer requires recovery"
            ) from self._blocking_error(self._consumer_error, self._recovery_error)

    def is_isolated(self, error):
        return self.deferred and network_recovery_code(error) in {
            "SIMULATION_OUTCOME_UNKNOWN", "SIMULATION_READBACK_PENDING",
        }

    def record_failure(self, child, exc, reason):
        if child not in self.failed:
            self.failed.append(child)
        self._recovery_error = self._blocking_error(self._recovery_error, exc)
        code = recovery_failure_code(exc)
        self.failure_codes[child] = code
        atomic_write_json(child / "execution_failure.json", {
            "status": "RECOVERY_REQUIRED", "batch_dir": str(child),
            "reason": SIMULATION_FAILURE_MESSAGES.get(code, reason),
            "exception_type": type(exc).__name__, "recovery_code": code,
        })
        if code in SIMULATION_FAILURE_MESSAGES:
            write_progress(f"回测组执行失败 · {SIMULATION_FAILURE_MESSAGES[code]}")
        if self.is_isolated(exc):
            write_progress("回测组待恢复，保留原占用；其他组按剩余槽位继续")

    def restore(self, entry, recovery, *, allow_submit=False):
        """Read original submissions before permitting any new POST or diagnosis."""
        child = self.groups.child(entry["group"])
        if allow_submit:
            self.wait_slot()
        elif self.deferred:
            # Original readers own their platform slots already.
            deadline = time.monotonic() + self.drain_timeout
            while len(self.jobs) >= self.slots:
                if time.monotonic() >= deadline:
                    raise BatchRecoveryRequired("original reader capacity wait timed out")
                self.collect(wait_seconds=2)
                self._check_consumer()
        self.attempted.add(child)
        try:
            result = recovery.restore_readback(
                child, execution_context=self.execution_context,
                deferred=self.deferred, allow_submit=allow_submit,
            )
            if not isinstance(result, dict):
                raise BatchRecoveryRequired("simulation recovery result unavailable")
            if result.get("status") == "SUBMITTED":
                self._register_handle(result, child)
            elif result.get("status") != "UNSUBMITTED" and not isinstance(result.get("alpha_results"), list):
                raise BatchRecoveryRequired("simulation recovery readback unavailable")
            if isinstance(result.get("alpha_results"), list):
                self._remember_readback(child, result)
            return result
        except SimulationBudgetExceeded:
            raise
        except Exception as exc:
            self.record_failure(child, exc, "original simulation recovery unresolved")
            if not self.is_isolated(exc):
                raise
            return None

    def _register_handle(self, result, child):
        if (result.get("status") != "SUBMITTED" or not isinstance(result.get("job_id"), str)
                or not result["job_id"] or result["job_id"] in self.jobs):
            raise BatchRecoveryRequired("simulation submit receipt is unavailable")
        self.jobs[result["job_id"]] = child

    def _start_consumer(self):
        if self._consumer is None:
            self._consumer = Thread(target=copy_context().run, args=(bind_log_context(self._consume),),
                                    name="regular-group-dispatch")
            self._consumer.start()

    def wait_slot(self, *, ready_head=False):
        if not self.deferred:
            return  # Serial submission is admitted by the shared Simulation coordinator.
        deadline = time.monotonic() + 1200
        waiting = False
        while True:
            if self._abort.is_set() or self.stopped():
                raise ResearchError(
                    "stop requested while waiting for a simulation slot"
                )
            if self.failed and not self.is_isolated(self._recovery_error):
                raise BatchRecoveryRequired("a simulation job requires recovery") from self._recovery_error
            if len(self.jobs) >= self.slots:
                if not waiting:
                    write_progress("研究槽位已满，等待任一回测完成")
                    waiting = True
                self.collect(wait_seconds=2)
            else:
                slots = self.gateway.call("simulation_slots", include_diagnostics=True)
                if (
                    not isinstance(slots, dict)
                    or slots.get("limit") != MAX_SLOTS
                    or type(slots.get("available")) is not int
                ):
                    raise ResearchError("simulation slot state unavailable")
                sample = {"task_reserved": self.slots, "account_pending": slots.get("pending"),
                          "available": slots["available"], "ready_head": int(ready_head),
                          "queued": self.queued_count, "in_flight": len(self.jobs),
                          **{key: slots.get(key) for key in ("task_pending",
                              "task_receipt_recorded", "task_unconfirmed")}}
                write_pipeline_progress("回测槽位观测", phase="slot_capacity_sample",
                                        workflow=self.workflow, metrics=sample)
                if slots["available"] > 0:
                    return slots
                if not self.jobs and self.failed:
                    raise BatchRecoveryRequired(
                        "remaining capacity belongs to unresolved groups"
                    ) from self._recovery_error
                if not waiting:
                    pending = slots.get("pending")
                    if type(pending) is int and 0 <= pending < MAX_SLOTS:
                        write_progress(
                            f"本任务 {self.slots} 个回测槽位已用满（包含此前未完成的回测占用）；"
                            f"账户共占用 {pending}/{MAX_SLOTS}，等待回测完成或恢复"
                        )
                    elif type(pending) is int and pending >= MAX_SLOTS:
                        write_progress(f"账户回测槽位已满 · 占用 {pending}/{MAX_SLOTS}，等待可用槽位")
                    else:
                        write_progress("当前任务暂无可用回测槽位，等待回测完成或恢复")
                    waiting = True
                blocked_started = time.monotonic()
                if self.jobs:
                    self.collect(wait_seconds=2)
                else:
                    time.sleep(2)
                write_pipeline_progress("回测槽位阻塞等待（起点采样）",
                                        phase="slot_blocked_interval", workflow=self.workflow,
                                        metrics={**sample, "wait_ms": round(
                                            (time.monotonic() - blocked_started) * 1000, 3)})
            if time.monotonic() >= deadline:
                raise BatchRecoveryRequired(
                    "simulation slot wait timed out; reconcile pending jobs"
                )

    def enqueue(self, entry):
        path, group = self.groups.load_group(entry)
        child = self.groups.child(entry["group"])
        ctx = self.groups.context
        child_context = self.groups.child_context(entry)
        if not self.groups.can_prepare(entry):
            raise BatchRecoveryRequired(
                "field child has execution evidence; explicit recovery required"
            )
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
            return False
        slot_started = time.monotonic()
        slot_snapshot = self.wait_slot(ready_head=True)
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

    def _consume(self):
        """One dispatcher owns all job IDs; Runtime workers poll independently.

        The producer owns the model/recorder; the dispatcher only uses the
        existing deferred preregistration/transport path. Qualification is
        committed by the research thread in group order; optional diagnostic
        reads have an independent bounded executor.
        """
        try:
            while True:
                self._check_consumer()
                if self._abort.is_set() or self.stopped():
                    break
                self._confirm_capacity()
                try:
                    entry = self._queue.get(timeout=0.2)
                    self._inventory_changed.set()
                except Empty:
                    if self._producer_done.is_set():
                        break
                    self.collect(wait_seconds=0)
                    if self.failed and not self.jobs:
                        # Only this thread may collect once the consumer owns
                        # the readers. Detect exhausted unknown slots even when
                        # the producer has no next group ready yet.
                        self.wait_slot()
                    continue
                try:
                    if self._abort.is_set() or self.stopped():
                        break
                    self.enqueue(entry)
                    self.collect(wait_seconds=0)
                finally:
                    self._queue.task_done()
        except Exception as exc:
            self._consumer_error = exc
        finally:
            # On any stop or error, do not dispatch further groups; preserve
            # their published plans and settle only already submitted jobs.
            try:
                self._drain_jobs()
            except Exception as exc:
                self._consumer_error = self._blocking_error(self._consumer_error, exc)
            finally:
                with self._capacity_condition:
                    self._capacity_condition.notify_all()

    def collect(self, *, wait_seconds):
        if not self.jobs:
            return
        response = self.gateway.call(
            "collect_simulation_job", job_ids=list(self.jobs), wait_seconds=wait_seconds
        )
        if not isinstance(response, dict):
            raise BatchRecoveryRequired(
                "simulation collector returned unreadable result"
            )
        if response.get("status") == "PENDING":
            return
        job_id = response.get("job_id")
        if job_id not in self.jobs:
            raise BatchRecoveryRequired("simulation collector returned unknown job")
        child = self.jobs[job_id]
        try:
            if response.get("status") != "COMPLETE":
                code = response.get("error_code")
                messages = NETWORK_FAILURE_MESSAGES | SIMULATION_FAILURE_MESSAGES
                if not isinstance(code, str) or code not in messages:
                    code = None
                raise BatchRecoveryRequired(
                    messages.get(code, "deferred simulation result unresolved"), code=code
                )
            raw = self.simulation.collect(child, response.get("result"))
            if not isinstance(raw, dict) or raw.get("error"):
                raise BatchRecoveryRequired("deferred simulation result is unreadable")
        except Exception as exc:
            self.record_failure(child, exc, "deferred simulation result unresolved")
        else:
            self._remember_readback(child, raw)
            write_pipeline_progress(f"回测结果已保存 · 可继续分配槽位 · {child.name}",
                                    phase="readback_ready", workflow=self.workflow,
                                    metrics={"queued": self.queued_count, "in_flight": max(0, len(self.jobs) - 1),
                                             "task_reserved": self.slots})
        finally:
            # The gateway has consumed the terminal receipt; retry recovery
            # from durable intent, never collect the same job twice.
            self.jobs.pop(job_id, None)

    def _drain_jobs(self):
        deadline = time.monotonic() + self.drain_timeout
        while self.jobs:
            if time.monotonic() >= deadline:
                raise BatchRecoveryRequired(
                    "job drain timed out; original intents remain unresolved"
                )
            self.collect(wait_seconds=2)
        if self.failed:
            raise BatchRecoveryRequired(
                "one or more deferred simulations require recovery"
            ) from self._blocking_error(self._consumer_error, self._recovery_error)

    def drain(self, *, on_progress=None):
        try:
            return self._drain(on_progress=on_progress)
        finally:
            # Never allow a read-only worker to outlive this execution lease.
            self.qualification_io.close()

    def _drain(self, *, on_progress=None):
        if self._consumer is None:
            return self._drain_jobs()
        # Called from field_plan finally: a failed/incomplete model round must
        # never dispatch remaining queued work automatically.
        if not self.generation_complete:
            self._abort.set()
        self._producer_done.set()
        # RPC calls have transport deadlines and job draining has its own deadline.
        # Keep the execution lease until this writer has actually stopped.
        try:
            while self._consumer.is_alive():
                if (on_progress is not None and self.generation_complete
                        and not self.stopped() and not self._abort.is_set()):
                    self._check_consumer()
                    on_progress()
                self._consumer.join(timeout=0.2)
        except BaseException:
            # Qualification failure must not leave the consumer running or
            # permit additional queued POSTs after execution ownership exits.
            self._abort.set()
            raise
        finally:
            self._consumer.join()
        self._check_consumer()
