"""Account-scoped dispatch, session ownership and witnessed worker shutdown."""

from concurrent.futures import Future
from contextlib import ExitStack
import os
from threading import Condition, Thread
from time import monotonic
from uuid import uuid4

from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.domain.task_execution import ExecutionGrant, TaskStorageError
from alpha_research.domain.tasks import task_display_name


def failure_code(exc):
    if isinstance(exc, (TaskStorageError, CatalogStorageError)):
        return exc.code
    return type(exc).__name__


class DatabaseSupervisor:
    def __init__(self, reader, writer, runtime_id, execute):
        self.reader = reader
        self.writer = writer
        self._runtime_id = runtime_id
        self._execute = execute
        self._condition = Condition()
        self._resources = ExitStack()
        self._epoch = None
        self._workers = {}
        self._closing = False
        self._failures = {}

    def current(self, task_id, *, launch_id=None, revision=None):
        row = self.reader.inspect(task_id)
        if ((launch_id is not None and row["launch_id"] != launch_id)
                or (revision is not None and row["revision"] != revision)):
            raise TaskStorageError("TASK_CHANGED")
        return row

    def rename(self, task_id, name, **expected):
        return self.writer.rename(self.current(task_id, **expected), task_display_name(name))

    def stop(self, task_id, **expected):
        return self.writer.stop(self.current(task_id, **expected), reason="user requested stop")

    def resume(self, task_id, *, command, target=None, workflow=None, mode=None, **expected):
        row = self.current(task_id, **expected)
        if (workflow and row["workflow"] != workflow) or (mode and row["mode"] != mode):
            raise ValueError("Workflow mismatch")
        return self.dispatch(self.writer.requeue(row, command=command, target=target))

    def resume_queue(self):
        self.writer.pause(False)
        self.dispatch()
        return self.reader.capacity()

    def dispatch(self, task=None):
        with self._condition:
            if self._closing:
                raise TaskStorageError("SUPERVISOR_CLOSING")
            try:
                self._claim_waiting()
            finally:
                if not self._workers and self._epoch is not None:
                    self._epoch = None
                    self._resources.close()
            if task is not None:
                return self.reader.observe(task["task_id"], task["launch_id"])

    def _claim_waiting(self):
        waiting = self.reader.waiting()
        if not waiting or self.reader.capacity()["stop_requested"]:
            return
        if self._epoch is None:
            try:
                self._epoch = self._resources.enter_context(self.writer.runtime(self._runtime_id))
            except CatalogStorageError as error:
                if error.code == "ACCOUNT_RUNTIME_BUSY":
                    return  # Registration succeeded. The active owner drains this project's queue.
                raise
        for row in waiting:
            if row["contract_version"] != RESEARCH_CONTRACT_VERSION or row["task_id"] in self._workers:
                continue
            lease = uuid4()
            try:
                claimed = self.writer.claim(row, runtime_id=self._runtime_id,
                                            runtime_epoch=self._epoch, lease=lease)
            except TaskStorageError as error:
                if error.sqlstate in {"40001", "23514"}:
                    continue
                raise
            tid = row["task_id"]
            self._failures.pop(tid, None)
            thread = Thread(target=self._watch, args=(claimed, lease), name="db-supervisor-" + tid)
            self._workers[tid] = claimed["launch_id"]
            thread.start()

    def wait(self, task_id, *, launch_id=None, external_timeout=None):
        """Observe the accepted generation. Only its owner can dispatch or witness exit."""
        if external_timeout is not None and (type(external_timeout) is not int or external_timeout < 0):
            raise ValueError("等待秒数必须为非负整数")
        if launch_id is None:
            launch_id = self.reader.inspect(task_id)["launch_id"]
        deadline = None if external_timeout is None else monotonic() + external_timeout
        while True:
            with self._condition:
                if self._workers.get(task_id) == launch_id:
                    remaining = None if deadline is None else max(0, deadline - monotonic())
                    self._condition.wait_for(lambda: self._workers.get(task_id) != launch_id, timeout=remaining)
                row = self.reader.observe(task_id, launch_id)
                if row.get("closed_at") or row.get("wait_status") in ("superseded", "owner_exit_unconfirmed"):
                    return row
                if row["contract_version"] != RESEARCH_CONTRACT_VERSION:
                    return {**row, "wait_status": "contract_incompatible"}
                if task_id in self._failures:
                    raise TaskStorageError(self._failures[task_id])
                if row["launch_status"] == "execution_unknown":
                    return {**row, "wait_status": "execution_unknown"}
                if row["launch_status"] == "queued" and self.reader.capacity()["stop_requested"]:
                    return {**row, "wait_status": "queue_paused"}
                remaining = None if deadline is None else deadline - monotonic()
                if remaining is not None and remaining <= 0:
                    return {**row, "wait_status": "timed_out"}
                self._condition.wait(timeout=1 if remaining is None else min(1, remaining))

    def _watch(self, claimed, lease):
        tid = claimed["task_id"]
        process_id = None
        outcome = Future()
        started = False
        try:
            try:
                prepared = self.writer.prepare(claimed, lease, process_id=os.getpid())
                process_id = os.getpid()
                worker = Thread(target=self._run, args=(prepared, lease, outcome), name="db-worker-" + tid)
                worker.start()
                started = True
                worker.join()
            finally:
                receipt = dict(task_id=tid, launch_id=claimed["launch_id"], runtime_id=self._runtime_id,
                               runtime_epoch=self._epoch, process_id=process_id)
                if started and not worker.is_alive():
                    receipt.update(kind="launch_exit", reason="supervisor joined research worker",
                                   exit_code=0 if outcome.done() and outcome.result() else 1)
                elif not started:
                    receipt.update(kind="launch_isolation", reason="worker never started", fence_id=uuid4().hex)
                else:
                    raise TaskStorageError("WORKER_EXIT_UNCONFIRMED")
                self._transition(tid, self.writer.close, lease, receipt=receipt)
        except Exception as exc:
            self._failures[tid] = failure_code(exc)
        finally:
            with self._condition:
                del self._workers[tid]
                try:
                    if not self._closing and tid not in self._failures:
                        self.dispatch()
                except Exception as exc:
                    self._failures[tid] = failure_code(exc)
                finally:
                    self._condition.notify_all()

    def _transition(self, task_id, operation, lease, **values):
        for attempt in range(3):
            try:
                return operation(self.reader.inspect(task_id), lease, **values)
            except TaskStorageError as exc:
                if exc.sqlstate != "40001" or attempt == 2:
                    raise

    def _run(self, prepared, lease, outcome):
        tid = prepared["task_id"]
        profile = prepared["mode"] == "profile"
        try:
            active = prepared if profile else self._transition(tid, self.writer.activate, lease)
            grant = ExecutionGrant.from_session(active, lease)
            try:
                self._execute(grant, self.writer.inputs(grant))
                status, reason = "completed", "research finished"
            except Exception as exc:
                status, reason = "unresolved", failure_code(exc)
            if not profile:
                current = self._transition(tid, self.writer.drain, lease)
                if current["stop_requested_at"]:
                    status, reason = "stopped", "user requested stop"
                elif status == "completed" and current["unsettled"]:
                    status, reason = "unresolved", "outstanding evidence"
                self._transition(tid, self.writer.finish, lease, status=status, reason=reason, unresolved_refs=[])
            outcome.set_result(not profile or status == "completed")
        except Exception as exc:
            self._failures[tid] = failure_code(exc)
            outcome.set_result(False)

    def close(self):
        with self._condition:
            self._closing = True
            self._condition.wait_for(lambda: not self._workers)
        self._resources.close()
