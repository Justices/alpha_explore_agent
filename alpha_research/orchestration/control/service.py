"""Advance explicit control checkpoints through an injected step executor."""

from alpha_research.domain.execution import ExecutionContext
import json
from pathlib import Path
from uuid import uuid4

from alpha_research.domain.policy import ResearchPolicySnapshot
from alpha_research.domain.time import advanced_time
from alpha_research.errors import ResearchControlError
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.orchestration.control.context import ControlStepBinding
from alpha_research.orchestration.control.task import (
    ControlTask,
    ControlBudget,
    StepCheckpoint,
    STEPS,
    TERMINAL,
)
from alpha_research.orchestration.control.repository import ControlTaskRepository
from alpha_research.orchestration.control.bindings import ControlTaskBindings
from alpha_research.orchestration.control.events import ControlTaskEvents
from alpha_research.orchestration.control.receipts import ControlRecoveryReceiptVerifier


class ControlTaskService:
    def __init__(self, state_root, *, adapter=None, config=None):
        self.state_root = Path(state_root).resolve()
        self.tasks = ControlTaskRepository(self.state_root)
        self.events = ControlTaskEvents(self.state_root)
        self.bindings = ControlTaskBindings(self.tasks, self.events)
        self.receipts = ControlRecoveryReceiptVerifier(self.bindings)
        self.policy = ResearchPolicySnapshot.capture(config or {})
        self._adapter = adapter

    @property
    def config(self):
        return self.policy.configuration

    @property
    def adapter(self):
        return self._adapter

    def load(self, task_id):
        return self.tasks.load(task_id).record()

    def create(self, workflow, request, *, task_id=None, budget=1):
        task_id = task_id or uuid4().hex
        now = advanced_time()
        task = ControlTask(
            task_id,
            workflow,
            json.dumps(request, allow_nan=False),
            tuple(StepCheckpoint(step) for step in STEPS),
            ControlBudget(budget),
            now,
            now,
            trace_json=json.dumps(
                {
                    "journal_ref": str(
                        self.state_root
                        / "state/logs/execution_events"
                        / f"{task_id}.jsonl"
                    ),
                    "hash_chain": "sha256",
                }
            ),
        )
        task = self.tasks.save(task)
        self.events.emit(
            task,
            "task.created",
            payload={
                "request_sha256": task.request_sha256,
                "budget_limit": budget,
                "scope": {
                    key: request[key]
                    for key in (
                        "region",
                        "delay",
                        "universe",
                        "dataset_ids",
                        "category",
                    )
                    if key in request
                },
            },
        )
        return task.record()

    def _commit(self, task):
        saved = self.tasks.save(task)
        self.events.project(saved)
        return saved

    def execute(self, task_id, *, adapter=None):
        try:
            with SingleWriterLock(self.tasks.execution_lock_path(task_id)):
                return self._execute_locked(
                    task_id, adapter=adapter or self._adapter
                ).record()
        except WriterLockError as exc:
            raise ResearchControlError(
                "another executor is already running this task"
            ) from exc

    def _execute_locked(self, task_id, *, adapter):
        if adapter is None:
            raise ResearchControlError(
                "offline adapter is required; live dispatch is disabled"
            )
        task = self.tasks.load(task_id)
        self.events.project(task)
        if task.status in TERMINAL:
            return task
        for step in STEPS:
            checkpoint = task.checkpoint(step)
            if checkpoint.status == "DONE":
                continue
            if checkpoint.status == "RUNNING":
                return self._commit(
                    task.block(step, "outcome_unknown_manual_reconciliation_required")
                )
            if (
                step == "execute"
                and task.budget.used + task.budget.reserved >= task.budget.limit
            ):
                return self._commit(task.block(step, "budget_exhausted"))
            task = self.tasks.save(task.begin_step(step))
            try:
                self.events.project(task)
                self.events.emit(
                    task,
                    "task.step_started",
                    step=step,
                    payload={"budget": task.budget.record()},
                )
            except Exception:
                # The executor has not been called. Release the reservation;
                # a trace outage alone must not invent an unknown domain action.
                self.tasks.save(task.defer_before_dispatch(step))
                raise
            binding = ControlStepBinding(
                task_id, step, self.tasks, self.bindings, self.events
            )
            context = ExecutionContext(observer=binding, binding=binding)
            try:
                outcome = adapter.run(
                    task.workflow,
                    step,
                    task.request,
                    task.checkpoint_outcomes(),
                    context=context,
                )
                # Bindings may have advanced this record during domain work.
                completed = self.tasks.load(task_id).complete_step(step, outcome)
            except Exception as exc:
                reason = (
                    "outcome_unknown_manual_reconciliation_required"
                    if step == "execute"
                    else type(exc).__name__
                )
                task = self._commit(self.tasks.load(task_id).block(step, reason))
                self.events.emit(
                    task,
                    "task.step_blocked",
                    step=step,
                    payload={
                        "reason_sha256": fingerprint_json({"reason": reason}),
                        "exception_type": type(exc).__name__,
                        "budget": task.budget.record(),
                    },
                )
                return task
            # Commit and projection failures are outside the executor failure
            # boundary. Reentry reads the durable checkpoint and repairs its
            # idempotent events; it never downgrades DONE to unknown work.
            task = self._commit(completed)
        task = self._commit(task.complete())
        return task

    def resume(self, task_id):
        if self.tasks.load(task_id).status == "BLOCKED":
            raise ResearchControlError(
                "blocked task requires explicit reconciliation; no automatic replay"
            )
        return self.execute(task_id)

    def reconcile(
        self, task_id, step, outcome, *, receipt_ref=None, receipt_sha256=None
    ):
        try:
            with SingleWriterLock(self.tasks.execution_lock_path(task_id)):
                task = self.tasks.load(task_id)
                receipt = self.receipts.verify(
                    task,
                    step,
                    outcome,
                    receipt_ref=receipt_ref,
                    receipt_sha256=receipt_sha256,
                )
                task = self._commit(
                    task.complete_step(step, outcome, reconciliation=receipt)
                )
                self.events.emit(
                    task,
                    "task.reconciled",
                    step=step,
                    payload={
                        "receipt_ref": receipt["receipt_ref"],
                        "receipt_sha256": receipt["receipt_sha256"],
                        "outcome_sha256": fingerprint_json(outcome),
                    },
                )
                return task.record()
        except WriterLockError as exc:
            raise ResearchControlError(
                "another executor is already running this task"
            ) from exc
