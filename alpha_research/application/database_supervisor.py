"""Account-scoped dispatch, session ownership and witnessed worker shutdown."""

from contextlib import ExitStack
from functools import partial
import os
from threading import Condition, Event, Lock, Thread
from time import monotonic

from alpha_research.application.launch_handoff import DeliveryGate, Launch
from alpha_research.application.task_actions import required_roles
from alpha_research.application.task_recovery import TaskControls, TaskObservation, TaskDispositions, current_task
from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.domain.task_execution import ExecutionGrant, TaskStorageError


def failure_code(exc):
    if isinstance(exc, (TaskStorageError, CatalogStorageError)):
        return exc.code
    return type(exc).__name__


class DatabaseSupervisor:
    def __init__(self, reader, writer, runtime_id, execute, *, observe=None, dispose=None, settle=None, available=None,
                 confirmation_timeout=10, receipts=None, runtime_closing=None):
        self.reader = reader
        self._writer = writer
        self._runtime_id = runtime_id
        self._execute = execute
        self._available = available
        self._confirmation_timeout = confirmation_timeout
        self._receipts = receipts
        self._runtime_closing = runtime_closing
        self._condition = Condition()
        self._resources = ExitStack()
        self._epoch = None
        self._pending = {}
        self._dispatch_lock = Lock()
        self._pulse = Event()
        self._monitor = None
        self._resident = False
        self.controls = TaskControls(reader, writer, self._revoke)
        self.reconcile = TaskObservation(reader, observe).reconcile
        dispositions = TaskDispositions(reader, dispose, settle)
        self.dispose = dispositions.dispose
        self.settle_batch = dispositions.settle_batch
        self._settle = settle
        self._closing = False
        self._shutdown = Event()
        self._deferred = None
        self._failures = {}

    def current(self, task_id, **expected):
        return current_task(self.reader, task_id, **expected)

    def rename(self, task_id, name, **expected):
        return self.controls.rename_task(task_id, name, **expected)

    def stop(self, task_id, **expected):
        return self.controls.stop(task_id, **expected)

    def _local(self, task_id, launch_id):
        item = self._pending.get(task_id)
        return item if item and item.row["launch_id"] == launch_id else None

    def _revoke(self, original):
        # Commit and network waits never hold this mutex. The stop reply is
        # published only after this generation can no longer hand anything off.
        with self._condition:
            launch = self._local(original["task_id"], original["launch_id"])
            if launch:
                launch.delivery.revoke()
                self._condition.notify_all()

    def delivery_for(self, grant):
        with self._condition:
            launch = self._local(grant.task_id, grant.launch_id)
            if not launch or launch.lease != grant.lease:
                raise TaskStorageError("ACCOUNT_RUNTIME_LOST")
            return launch.delivery

    def resume(self, task_id, *, command, target=None, workflow=None, mode=None, action_id=None, **expected):
        if command == "reconcile":
            return self.reconcile(task_id, workflow=workflow, **expected)
        if not action_id or not expected.get("launch_id") or not expected.get("revision"):
            raise TaskStorageError("PRECONDITION_REQUIRED")
        # The original generation must be used even if another continuation has since completed.
        row = dict(task_id=task_id, contract_version=RESEARCH_CONTRACT_VERSION, **expected)
        if workflow or mode or self._available is not None:
            try:
                current = self.reader.inspect(task_id)
            except TaskStorageError as exc:
                if exc.code != "TASK_NOT_FOUND":
                    raise
                prior = self.reader.action(task_id, action_id)
                if prior["deleted"]:
                    return dict(prior, replayed=True)
                raise
            if (workflow and current["workflow"] != workflow) or (mode and current["mode"] != mode):
                raise ValueError("Workflow mismatch")
            if self._available is not None:
                needed = required_roles(command, target, mode=current["mode"])
                if not all(self._available(role) for role in needed):
                    # SQL may return an identical past decision but must not create another generation.
                    row["replay_only"] = True
        accepted = self._writer.requeue(row, command=command, target=target, action_id=action_id)
        if accepted["replayed"]:
            return accepted
        self.dispatch()
        return accepted

    def queue_status(self):
        return self.reader.capacity()

    def resume_queue(self, operation_id, expected):
        accepted = self._writer.control_queue("resume-queue", operation_id, expected)
        if not accepted["replayed"]:
            self.dispatch()
        return accepted

    def monitor(self):
        """A resident host periodically checks its own project, including an initially empty queue."""
        with self._dispatch_lock:
            if not self._closing:
                self._resident = True
                self._start_monitor()

    def _start_monitor(self):
        if self._monitor is None:
            thread = Thread(target=self._poll, name="task-queue", daemon=True)
            thread.start()
            self._monitor = thread

    def _poll(self):
        delay = 1
        while True:
            notified = self._pulse.wait(delay)
            self._pulse.clear()
            with self._dispatch_lock:
                try:
                    self._check()
                except Exception as error:
                    self._failures["queue"] = failure_code(error)
                if not self._pending and (self._closing or not self._resident):
                    self._monitor = None
                    return
            delay = 1 if notified or self._pending else min(30, delay * 2)

    def dispatch(self, task=None):
        with self._dispatch_lock:
            if self._closing:
                raise TaskStorageError("SUPERVISOR_CLOSING")
            self._check()
        if task is not None:
            return self.reader.observe(task["task_id"], task["launch_id"])

    def _check(self):
        try:
            for launch in list(self._pending.values()):
                if launch.stage == "closed" and launch.supervisor.finished():
                    self._pending.pop(launch.task)
                elif launch.stage == "claim" or launch.supervisor.finished():
                    self._recover(launch)
            if (not self._closing and not self._delivery_blocked()
                    and not any(self._overdue(item) for item in self._pending.values())
                    and (self._epoch is None or not self._writer.delivery_revoked(epoch=self._epoch))):
                self._claim_waiting()
        finally:
            if self._pending:
                self._start_monitor()
            elif self._epoch is not None:
                self._epoch = None
                self._resources.close()
            with self._condition:
                self._condition.notify_all()

    def _claim_waiting(self):
        capacity = self.reader.capacity()
        if (capacity["stop_requested"] or not capacity["reconciled"]
                or not capacity.get("capacity_valid", True)):
            return
        if self._epoch is None and capacity.get("unconfirmed"):
            return
        waiting = self.reader.waiting()
        if not waiting:
            return
        if self._epoch is None:
            try:
                self._epoch = self._resources.enter_context(self._writer.runtime(self._runtime_id))
            except (CatalogStorageError, TaskStorageError) as error:
                if error.code in {"ACCOUNT_RUNTIME_BUSY", "CAPACITY_WAIT", "RUNTIME_UNCONFIRMED"}:
                    return
                raise
        revoked = partial(self.delivery_revoked, epoch=self._epoch)
        for row in waiting:
            if self._closing or self._delivery_blocked():
                break
            if row["contract_version"] != RESEARCH_CONTRACT_VERSION or row["task_id"] in self._pending:
                continue
            launch = Launch(row, self._epoch, delivery=DeliveryGate(self._condition, revoked))
            self._pending[launch.task] = launch
            self._failures.pop(launch.task, None)
            try:
                launch.row = self._writer.claim(row, runtime_id=self._runtime_id,
                                                runtime_epoch=self._epoch, lease=launch.lease)
            except Exception as error:
                if failure_code(error) in {"TASK_CHANGED", "CAPACITY_WAIT", "TRANSACTION_ABORTED"}:
                    self._pending.pop(launch.task)
                    continue
                self._recover(launch)
                if launch.stage == "claim" and launch.task in self._pending:
                    break
                if launch.task not in self._pending and failure_code(error) == "TASK_REJECTED":
                    raise
                continue
            self._handoff(launch)

    def _handoff(self, launch):
        launch.confirmed()
        launch.stage = "supervisor"
        if not launch.supervisor.start("db-supervisor-" + launch.task, lambda: self._watch(launch)):
            launch.witness(self._runtime_id, exited=False)
            self._recover(launch)

    def _confirm(self, launch):
        return self._writer.confirm(launch.row, launch.lease, runtime_id=self._runtime_id,
                                    runtime_epoch=launch.epoch)

    def _recover(self, launch):
        try:
            if launch.stage == "retain_ack":
                self._check_receipts(launch)
            row = self._confirm(launch)
            if (row.get("closed_at") or row.get("wait_status") == "superseded"
                    or row["launch_status"] == "queued"):
                self._pending.pop(launch.task)
                return
            launch.row = row
            launch.process_id = row.get("process_id")
            if (launch.stage == "claim" and row["launch_status"] == "starting"
                    and not self._shutdown.is_set() and not row.get("stop_requested_at")):
                self._handoff(launch)
                return
            if launch.stage == "worker":
                if not launch.worker.finished():
                    return
                launch.worker.thread.join()
                launch.witness(self._runtime_id, exited=True)
            if launch.receipt is None:
                launch.witness(self._runtime_id, exited=False)
            self._close_launch(launch)
            self._pending.pop(launch.task)
        except Exception as error:
            launch.failed(failure_code(error))

    def _check_receipts(self, launch):
        if self._receipts and self._receipts.pending(launch.row["launch_id"]):
            launch.stage = "retain_ack"
            self._receipts.confirm(launch.row["launch_id"])
            launch.stage = "close"

    def _close_launch(self, launch):
        launch.delivery.revoke()
        self._check_receipts(launch)
        if launch.delivery.inflight():
            raise TaskStorageError("DELIVERY_IN_FLIGHT")
        self._transition(launch.task, self._writer.close, launch.lease, receipt=launch.receipt)
        launch.stage = "closed"
        if self._settle:
            self._settle(self.reader.inspect(launch.task))

    def wait(self, task_id, *, launch_id=None, external_timeout=None):
        if external_timeout is not None and (type(external_timeout) is not int or external_timeout < 0):
            raise ValueError("等待秒数必须为非负整数")
        if launch_id is None:
            launch_id = self.reader.inspect(task_id)["launch_id"]
        deadline = None if external_timeout is None else monotonic() + external_timeout
        while True:
            with self._condition:
                pending = self._local(task_id, launch_id)
            row = self.reader.observe(task_id, launch_id)
            with self._condition:
                if pending is not self._local(task_id, launch_id):
                    # A local owner arrived or finished during the database read.
                    # Never apply an external timeout to its stale in-flight snapshot.
                    continue
            if pending and row.get("reserved_slots") is not None:
                pending.observed_slots = row["reserved_slots"]
            if pending and self._overdue(pending):
                raise TaskStorageError("RUNTIME_UNCONFIRMED", pending=(self._report(pending),))
            if row.get("closed_at") or row.get("wait_status") in ("superseded", "owner_exit_unconfirmed"):
                return row
            if row["contract_version"] != RESEARCH_CONTRACT_VERSION:
                return {**row, "wait_status": "contract_incompatible"}
            if row["launch_status"] == "execution_unknown":
                return {**row, "wait_status": "execution_unknown"}
            if row["launch_status"] == "queued":
                capacity = self.reader.capacity()
                if capacity["stop_requested"]:
                    return {**row, "wait_status": "queue_paused"}
                if not capacity["reconciled"]:
                    return {**row, "wait_status": "account_unreconciled"}
                if row.get("queue_eligible") is False:
                    return {**row, "wait_status": "queue_changed_or_incompatible"}
            remaining = None if pending or deadline is None else deadline - monotonic()
            if remaining is not None and remaining <= 0:
                return {**row, "wait_status": "timed_out", "pending_step": None}
            since = pending.error_since if pending else None
            if since is not None:
                remaining = max(0, since + self._confirmation_timeout - monotonic())
            with self._condition:
                self._condition.wait(timeout=1 if remaining is None else min(1, remaining))

    def _watch(self, launch):
        try:
            launch.stage = "prepare"
            try:
                prepared = self._writer.prepare(launch.row, launch.lease, process_id=os.getpid())
            except Exception:
                prepared = self._confirm(launch)
                if (prepared.get("launch_status") != "running" or prepared.get("process_id") != os.getpid()
                        or prepared.get("stop_requested_at") or self._shutdown.is_set()):
                    return
            launch.process_id = os.getpid()
            if launch.delivery.revoked():
                launch.witness(self._runtime_id, exited=False)
                self._close_launch(launch)
                return
            if not launch.worker.start("db-worker-" + launch.task, lambda: self._run(prepared, launch)):
                launch.witness(self._runtime_id, exited=False)
            else:
                launch.stage = "worker"
                launch.worker.thread.join()
                launch.witness(self._runtime_id, exited=True)
            self._close_launch(launch)
        except BaseException as error:
            launch.failed(failure_code(error))
        finally:
            self._pulse.set()
            with self._condition:
                self._condition.notify_all()

    def _transition(self, task_id, operation, lease, **values):
        for attempt in range(3):
            try:
                return operation(self.reader.inspect(task_id), lease, **values)
            except TaskStorageError as exc:
                if exc.code not in {"TASK_CHANGED", "TRANSACTION_ABORTED"} or attempt == 2:
                    raise

    def _run(self, prepared, launch):
        lease = launch.lease
        tid = prepared["task_id"]
        profile = prepared["mode"] == "profile"
        try:
            active = prepared if profile else self._transition(tid, self._writer.activate, lease)
            grant = ExecutionGrant.from_session(active, lease)
            try:
                self._execute(grant, self._writer.inputs(grant))
                status, reason = "completed", "research finished"
            except Exception as exc:
                status, reason = "unresolved", failure_code(exc)
            if not profile:
                current = self._transition(tid, self._writer.drain, lease)
                if current["stop_requested_at"]:
                    status, reason = "stopped", "user requested stop"
                elif status == "completed" and current["unsettled"]:
                    status, reason = "unresolved", "outstanding evidence"
                self._transition(tid, self._writer.finish, lease, status=status, reason=reason, unresolved_refs=[])
            launch.outcome = not profile or status == "completed"
        except Exception as exc:
            self._failures[tid] = failure_code(exc)
            launch.outcome = False

    def _delivery_blocked(self):
        return bool((self._runtime_closing and self._runtime_closing())
                    or (self._receipts and self._receipts.blocked()))

    def delivery_revoked(self, *, epoch=None):
        return self._shutdown.is_set() or self._writer.delivery_revoked(epoch=epoch) or self._delivery_blocked()

    def _overdue(self, launch):
        since = launch.error_since
        return since is not None and monotonic() - since >= self._confirmation_timeout

    def _report(self, launch):
        result = launch.report()
        if self._receipts:
            attempts = self._receipts.pending(result["launch_id"])
            if attempts:
                result["ack_attempt_ids"] = attempts
        return result

    def _unconfirmed(self):
        return tuple(self._report(item) for item in self._pending.copy().values())

    def after_drain(self, release):
        """Host-owned pools and credentials must outlive all local users."""
        with self._condition:
            if self._deferred is not None:
                self._deferred.callback(release)
                return
        release()

    def _drain(self):
        with self._dispatch_lock:
            monitor = self._monitor
        if monitor:
            monitor.join()
        with self._condition:
            retained, self._deferred = self._deferred, None
        retained.close()

    def _defer(self, resources):
        with self._condition:
            pending = self._unconfirmed()
            if self._deferred is None:
                self._deferred = ExitStack()
                Thread(target=self._drain, name="task-drain", daemon=True).start()
            if resources is not None:
                self._deferred.callback(resources.pop_all().close)
        raise TaskStorageError("RUNTIME_UNCONFIRMED", pending=pending)

    def drain(self, *, resources=None):
        """A completed CLI command retires queue admission without cancelling claimed work."""
        self._closing = True
        self._pulse.set()
        while not self._dispatch_lock.acquire(timeout=0.25):
            if any(self._overdue(item) for item in self._pending.copy().values()):
                self._defer(resources)
        try:
            monitor = self._monitor
        finally:
            self._dispatch_lock.release()
        while monitor and monitor.is_alive():
            if any(self._overdue(item) for item in self._pending.copy().values()):
                self._defer(resources)
            monitor.join(timeout=0.25)
        if self._pending:
            self._defer(resources)
        self._resources.close()

    def close(self, *, timeout=10, resources=None):
        """Stop admission immediately. Only the original monitor may drain unresolved launches."""
        with self._condition:
            self._shutdown.set()
            self._closing = True
            self._condition.notify_all()
        self._pulse.set()
        deadline = monotonic() + timeout
        acquired = self._dispatch_lock.acquire(timeout=max(0, deadline - monotonic()))
        if acquired:
            self._dispatch_lock.release()
            monitor = self._monitor
            if monitor:
                monitor.join(timeout=max(0, deadline - monotonic()))
        thread = self._monitor
        if not acquired or (thread and thread.is_alive()) or self._pending:
            self._defer(resources)
        self._resources.close()
