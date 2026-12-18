"""One bounded, slot-aware queue for admitted multi-expression simulations."""

from abc import ABC, abstractmethod
from contextvars import copy_context
from contextlib import contextmanager
from queue import Queue, Empty, Full
from threading import Condition, Event, Thread
import time

from alpha_research.domain.platform_failures import (
    NETWORK_FAILURE_MESSAGES, SIMULATION_FAILURE_MESSAGES, network_recovery_code, recovery_failure_code,
)
from alpha_research.observability import bind_log_context
from alpha_research.progress import write_pipeline_progress, write_progress
from alpha_research.simulation.budget import SimulationBudgetExceeded
from alpha_research.errors import BatchRecoveryRequired, ResearchError
from alpha_research.domain.simulation_limits import MAX_SLOTS, simulation_slots


def available_slots(gateway, *, diagnostics=False):
    """Read-only scheduling hint. The account gate still owns final admission."""
    slot_state = gateway.call("simulation_slots", **({"include_diagnostics": True} if diagnostics else {}))
    if (not isinstance(slot_state, dict) or slot_state.get("limit") != MAX_SLOTS
            or type(slot_state.get("available")) is not int
            or not 0 <= slot_state["available"] <= MAX_SLOTS):
        raise ResearchError("simulation slot state unavailable")
    return slot_state


def supports_deferred(gateway, execution_context):
    return ((execution_context is None or not execution_context.controlled)
            and getattr(gateway, "supports_deferred_simulations", False) is True)


class SimulationQueue(ABC):
    """Single writer for submitted jobs, with independent Runtime readers."""

    def __init__(self, *, gateway, stop_flag, slots, deferred, workflow,
                 drain_timeout=1200, prefill_groups=1):
        self.gateway = gateway
        self.deferred = deferred
        self.workflow = workflow
        self.stop_flag = stop_flag
        self.slots = simulation_slots(slots)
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
        write_pipeline_progress(f"回测流水线 · {'并行生产消费' if deferred else '分阶段执行'}",
                                phase="pipeline_mode", workflow=self.workflow,
                                metrics={"deferred": int(deferred), "task_reserved": self.slots,
                                         "queue_capacity": self._queue.maxsize})

    @abstractmethod
    def enqueue(self, entry):
        """Dispatch one published group after waiting for admission."""

    @abstractmethod
    def _collect_result(self, child, result):
        """Verify and persist a terminal response against its own intent."""

    @abstractmethod
    def _remember_readback(self, child, raw):
        """Publish the verified result to the owning workflow."""

    @abstractmethod
    def _write_failure(self, child, exc, reason, code):
        """Record the failure against this group without releasing occupancy."""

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
        self._write_failure(child, exc, reason, code)
        if code in SIMULATION_FAILURE_MESSAGES:
            write_progress(f"回测组执行失败 · {SIMULATION_FAILURE_MESSAGES[code]}")
        if self.is_isolated(exc):
            write_progress("回测组待恢复，保留原占用；其他组按剩余槽位继续")

    submission_lock = None

    @contextmanager
    def admission(self, *, ready_head=False):
        """Keep the final capacity check and POST in one task transaction."""
        while True:
            snapshot = self.wait_slot(ready_head=ready_head)
            if self.submission_lock is None:
                yield snapshot
                return
            with self.submission_lock:
                if self.deferred:
                    snapshot = available_slots(self.gateway, diagnostics=True)
                    if not snapshot["available"]:
                        continue
                if self._abort.is_set() or self.stopped():
                    raise ResearchError("stopped before simulation admission")
                yield snapshot
                return

    def restore_original(self, child, restore, *, allow_submit=False):
        """Restore an original reader or an explicitly proven unsubmitted group."""
        if allow_submit:
            with self.admission():
                return self._restore_admitted(child, restore, allow_submit=True)
        if self.deferred:
            self.wait_reader()
        return self._restore_admitted(child, restore, allow_submit=False)

    def _restore_admitted(self, child, restore, *, allow_submit):
        self.attempted.add(child)
        try:
            result = restore(child, deferred=self.deferred, allow_submit=allow_submit)
            if not isinstance(result, dict):
                raise BatchRecoveryRequired("simulation recovery result unavailable")
            if result.get("status") == "SUBMITTED":
                self._register_handle(result, child)
            elif result.get("status") == "UNSUBMITTED":
                if allow_submit:
                    raise BatchRecoveryRequired("proven unsubmitted group could not be resumed")
            elif isinstance(result.get("alpha_results"), list):
                self._remember_readback(child, result)
            else:
                raise BatchRecoveryRequired("simulation recovery readback unavailable")
            return result
        except SimulationBudgetExceeded:
            raise
        except Exception as exc:
            self.record_failure(child, exc, "original simulation recovery unresolved")
            if not self.is_isolated(exc):
                raise
            return None

    def wait_reader(self):
        """Existing readers already own their platform slots."""
        deadline = time.monotonic() + self.drain_timeout
        while len(self.jobs) >= self.slots:
            if self.stopped():
                raise ResearchError("stopped while restoring simulation readers")
            if time.monotonic() >= deadline:
                raise BatchRecoveryRequired("original reader capacity wait timed out")
            self.collect(wait_seconds=2)
            self._check_consumer()

    def _register_handle(self, result, child):
        if (not isinstance(result, dict) or result.get("status") != "SUBMITTED" or not isinstance(result.get("job_id"), str)
                or not result["job_id"] or result["job_id"] in self.jobs):
            raise BatchRecoveryRequired("simulation submit receipt is unavailable")
        self.jobs[result["job_id"]] = child

    def _start_consumer(self):
        if self._consumer is None:
            self._consumer = Thread(target=copy_context().run, args=(bind_log_context(self._consume),),
                                    name=f"{self.workflow}-group-dispatch")
            self._consumer.start()

    def wait_slot(self, *, ready_head=False):
        if not self.deferred:
            return  # Serial submission is admitted by the shared Simulation coordinator.
        deadline = time.monotonic() + self.drain_timeout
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
                slots = available_slots(self.gateway, diagnostics=True)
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

    def _consume(self):
        """Consume published entries, then drain only already submitted jobs."""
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
            raw = self._collect_result(child, response.get("result"))
            if not isinstance(raw, dict) or raw.get("error"):
                raise BatchRecoveryRequired("deferred simulation result is unreadable")
            self._remember_readback(child, raw)
        except Exception as exc:
            self.record_failure(child, exc, "deferred simulation result unresolved")
        else:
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
        if self._consumer is None:
            return self._drain_jobs()
        # A failed or incomplete producer cannot authorize further dispatch.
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
            # A callback failure must not leave the consumer running or
            # permit additional queued POSTs after execution ownership exits.
            self._abort.set()
            raise
        finally:
            self._consumer.join()
        self._check_consumer()
