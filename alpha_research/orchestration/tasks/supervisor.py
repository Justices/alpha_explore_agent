"""The sole owner of task queue, launch generations and terminal task state."""

from collections import deque
from contextlib import contextmanager
from alpha_research.clock import utc_now_iso as now
import json
from threading import Event, RLock, Thread
from uuid import uuid4

from alpha_research.state.capacity import SlotAdmissionError
from alpha_research.observability import get_logger, log_context, failure_detail

logger = get_logger(__name__)
from alpha_research.domain.tasks import LaunchSpec
from alpha_research.domain.research_contract import current_research_contract, require_current_research_contract
from alpha_research.state.launch_lifecycle import PROTOCOL, read_receipt
from alpha_research.integrations.process.observation import ProcessObserver
from alpha_research.state.store import atomic_write_json, update_stop_flag
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError


class TaskSupervisor:
    def __init__(
        self, *, tasks, admission, launcher, configuration, recovery, migrations
    ):
        self.tasks = tasks
        self.admission = admission
        self.launcher = launcher
        self.configuration = configuration
        self.recovery = recovery
        self.migrations = migrations
        self.lock = RLock()
        self.threads = {}
        self.pending = deque()
        self.explicit_pending = set()
        self.closed = False
        self.accepting = True
        self.queue_paused = False
        self._wake = Event()
        self._scheduler = None
        self._lease = None

    def open(self, *, background=True, restore_waiting=True):
        if self._lease is not None or self.closed:
            raise RuntimeError("task supervisor cannot be reopened")
        lease = SingleWriterLock(self.tasks.root / "state" / "task-supervisor.lock")
        lease.__enter__()
        self._lease = lease
        try:
            self.migrations.run()
            self._restore_waiting(restore_waiting)
            if background:
                self._scheduler = Thread(
                    target=self._schedule, name="research-admission", daemon=True
                )
                self._scheduler.start()
        except BaseException:
            lease.__exit__(None, None, None)
            self._lease = None
            raise
        return self

    def _restore_waiting(self, restore_waiting):
        rows = []
        for row in self.tasks.list():
            if row["status"] == "queued":
                if not restore_waiting:
                    continue
                manifest, receipt, lease = self.tasks.launch_paths(
                    row["task_id"], row["launch_id"]
                )
                try:
                    with SingleWriterLock(lease):
                        saved = json.loads(manifest.read_text(encoding="utf-8"))
                        if (
                            saved.get("status") == "queued"
                            and read_receipt(receipt, row["launch_id"]) is None
                        ):
                            if current_research_contract(row):
                                rows.append(row)
                            else:
                                # Preserve the old queue receipt, but do not
                                # allow this launch to acquire new work.
                                logger.warning("RESEARCH_CONTRACT_INCOMPATIBLE: historical queued task not restored",
                                               extra={"task_id": row["task_id"]})
                            continue
                except (OSError, ValueError, KeyError, TypeError, WriterLockError):
                    pass
                row["status"] = "execution_unknown"
                self.tasks.save(row)
                self.reconcile_exit(row)
            else:
                self.reconcile_exit(row)
        self.pending.extend(
            row["task_id"]
            for row in sorted(
                rows,
                key=lambda item: (
                    item.get("queued_at", item["created_at"]),
                    item["task_id"],
                ),
            )
        )
        # Restart is not authorization to run previously queued model work.
        self.queue_paused = bool(rows)

    def _schedule(self):
        while not self._wake.wait(0.5):
            try:
                self.dispatch_ready()
            except (OSError, ValueError, RuntimeError) as exc:
                logger.error("任务调度暂停 error=%s", failure_detail(exc))
                with self.lock:
                    self.queue_paused = True

    def enqueue(self, row, command, workflow):
        require_current_research_contract(row)
        with self.lock:
            if self.closed or not self.accepting or self._lease is None:
                raise RuntimeError("task supervisor is not accepting work")
            launch_id = uuid4().hex
            manifest, _, _ = self.tasks.launch_paths(row["task_id"], launch_id)
            manifest.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                manifest,
                {
                    "schema_version": 1,
                    "launch_id": launch_id,
                    "task_id": row["task_id"],
                    "lifecycle_protocol": PROTOCOL,
                    "status": "queued",
                    "workflow": workflow,
                    "args": list(command),
                    "started_at": now(),
                    "updated_at": now(),
                },
            )
            row.update(
                launch_id=launch_id,
                active_workflow=workflow,
                active_args=list(command),
                status="queued",
                queued_at=now(),
                stop_requested=False,
                local_exit_verified=False,
            )
            row.pop("old_process_may_be_running", None)
            row.pop("exit_acknowledged_at", None)
            row.pop("exit_acknowledged_launch_id", None)
            row.pop("runtime_id", None)
            self.tasks.save(row)
            self.pending.append(row["task_id"])
            self.explicit_pending.add(row["task_id"])
            logger.info("任务已入队", extra={"task_id": row["task_id"], "launch_id": launch_id,
                                            "workflow": workflow})
        if self._scheduler is not None:
            self.dispatch_ready()
        return self.tasks.load(row["task_id"])

    def dispatch_ready(self, *, background=True):
        with self.lock:
            runtime = self.admission.runtime
            if self.closed or runtime.closing.is_set():
                return
            for pending_id in tuple(self.pending):
                task_stop = self.tasks.stop_path(pending_id)
                if task_stop.exists() or task_stop.is_symlink():
                    stopped_row = self.tasks.load(pending_id)
                    stopped_row.update(
                        status="cancelled",
                        stop_requested=True,
                        local_exit_verified=True,
                    )
                    self.tasks.save(stopped_row)
                    self.pending.remove(pending_id)
                    self.explicit_pending.discard(pending_id)
            while self.pending:
                eligible = self._eligible_pending()
                if not eligible:
                    return
                task_id = eligible[0]
                row = self.tasks.load(task_id)
                if row["status"] != "queued":
                    self.pending.remove(task_id)
                    self.explicit_pending.discard(task_id)
                    continue
                inspection = self.admission.inspect(row)
                if not inspection["can_admit"]:
                    # Only explicit recovery may bypass FIFO to reclaim its
                    # own unresolved remote occupancy and unblock the queue.
                    waiting_for_cognition = row["slots"] == 0
                    recoverable = [self.tasks.load(key) for key in eligible[1:]]
                    row = next(
                        (
                            item
                            for item in recoverable
                            if item["status"] == "queued"
                            and item.get("recovery_requested") is True
                            and inspection["platform"]["by_task"].get(
                                item["task_id"], 0
                            )
                            and self.admission.inspect(item)["can_admit"]
                        ),
                        None,
                    )
                    if row is None:
                        # Different resource class: zero-slot cognition neither
                        # bypasses another eligible Simulation task nor waits for remote slots.
                        other = next((item for item in recoverable if item["status"] == "queued"
                                      and (item["slots"] == 0) != waiting_for_cognition), None)
                        row = other if other is not None and self.admission.inspect(other)["can_admit"] else None
                    if row is None:
                        logger.debug("等待任务容量准入", extra={"task_id": task_id})
                        return
                    task_id = row["task_id"]
                try:
                    require_current_research_contract(row)
                    self.configuration.verify(self.tasks.configuration(task_id), row)
                    binding = self.admission.reserve(row)
                    if binding is None:
                        return
                except SlotAdmissionError:
                    logger.debug("等待可用 Simulation Slot", extra={"task_id": task_id})
                    return
                try:
                    manifest, _, lease = self.tasks.launch_paths(
                        task_id, row["launch_id"]
                    )
                    with SingleWriterLock(lease):
                        saved = json.loads(manifest.read_text(encoding="utf-8"))
                        if saved.get("status") != "queued":
                            raise ValueError("task launch is no longer queued")
                        row.update(status="running", runtime_id=binding.runtime_id)
                        self.tasks.save(row)
                        atomic_write_json(
                            manifest,
                            {
                                **saved,
                                "status": "running",
                                "runtime_id": binding.runtime_id,
                            },
                        )
                    self.pending.remove(task_id)
                    self.explicit_pending.discard(task_id)
                    spec = LaunchSpec(
                        binding,
                        row["active_workflow"],
                        tuple(row["active_args"]),
                        json.dumps(row.get("models")),
                        row.get("attached") is True,
                    )
                    logger.info("任务容量已预留 slots=%s", binding.slots,
                                extra={"task_id": task_id, "launch_id": row["launch_id"],
                                       "workflow": row["active_workflow"]})
                    if background:
                        thread = Thread(
                            target=self._run,
                            args=(spec,),
                            name="research-" + task_id[:8],
                            daemon=True,
                        )
                        self.threads[task_id] = thread
                        thread.start()
                    else:
                        self._run(spec)
                except BaseException as exc:
                    logger.error("任务分派异常 error=%s", failure_detail(exc), extra={"task_id": task_id})
                    self.threads.pop(task_id, None)
                    self.admission.retire(task_id)
                    if task_id in self.pending:
                        self.pending.remove(task_id)
                    self.explicit_pending.discard(task_id)
                    latest = self.tasks.load(task_id)
                    latest["status"] = "execution_unknown"
                    self.tasks.save(latest)
                    raise

    def _run(self, spec):
        task_id = spec.binding.task_id
        with log_context(task_id=task_id, launch_id=spec.binding.launch_id, workflow=spec.workflow):
            logger.info("任务开始执行 attached=%s", spec.attached)
            try:
                self.launcher.run(spec)
            except Exception as exc:
                logger.error("任务执行边界异常 error=%s", failure_detail(exc))
                raise
            finally:
                with self.lock:
                    try:
                        self.threads.pop(task_id, None)
                        row = self.reconcile_exit(self.tasks.load(task_id))
                        logger.info("任务退出核对 status=%s local_exit_verified=%s",
                                    row.get("status"), row.get("local_exit_verified", False))
                    finally:
                        self.admission.retire(task_id)

    @contextmanager
    def maintenance(self, task_id, *, deleting_task=False):
        """Serialize removal with dispatch without cancelling a failed deletion."""
        with self.lock:
            if task_id in self.threads:
                raise ValueError("任务正在运行，请等待退出后删除")
            if not deleting_task and task_id in self.pending:
                raise ValueError("研究仍在排队，请先停止并等待退出")
            with self.admission.runtime.task_maintenance(task_id):
                try:
                    yield
                finally:
                    # Purging staged files can fail after task.json has gone.
                    # A rollback, in contrast, must preserve the original FIFO position.
                    if deleting_task and task_id in self.pending and not self.tasks.exists(task_id):
                        self.pending.remove(task_id)
                        self.explicit_pending.discard(task_id)

    def reconcile_exit(self, row, *, lease_held=False):
        task_id = row["task_id"]
        if (
            row["status"] not in {"running", "recovering", "execution_unknown"}
            or task_id in self.threads
        ):
            return row
        observed = ProcessObserver().inspect(
            self.tasks.workspace(task_id),
            row["launch_id"],
            workflow=row["active_workflow"],
            lease_held=lease_held,
            execution_lock=self.tasks.execution_lock(task_id),
        )
        for key in ("old_process_may_be_running", "receipt_error"):
            row.pop(key, None)
        row.update(observed)
        self.tasks.save(row)
        return row

    def resume_queue(self):
        with self.lock:
            self.queue_paused = False
        self.dispatch_ready()
        return {"queue_paused": self.queue_paused}

    def request_stop(self, task_id, *, expected_launch_id=None, expected_revision=None):
        with self.lock:
            row = self.tasks.load(task_id)
            if ((expected_launch_id is not None and row.get("launch_id") != expected_launch_id)
                    or (expected_revision is not None and row.get("revision") != expected_revision)):
                raise ValueError("task launch generation or revision changed")
            if row["status"] not in {
                "queued",
                "running",
                "recovering",
                "execution_unknown",
            }:
                raise ValueError("task has already exited")
            update_stop_flag(self.tasks.stop_path(task_id), True)
            row["stop_requested"] = True
            if row["status"] == "queued":
                if task_id in self.pending:
                    self.pending.remove(task_id)
                self.explicit_pending.discard(task_id)
                row.update(status="cancelled", local_exit_verified=True)
            self.tasks.save(row)
            logger.info("收到任务停止请求 status=%s", row["status"],
                        extra={"task_id": task_id, "launch_id": row.get("launch_id"),
                               "workflow": row.get("active_workflow")})
            return row

    def acknowledge_exit(self, task_id):
        with self.lock:
            row = self.tasks.load(task_id)
            if row["status"] != "execution_unknown" or task_id in self.threads:
                raise ValueError("task does not have an interrupted execution")
            workspace = self.tasks.workspace(task_id)
            manifest, receipt, lease = self.tasks.launch_paths(
                task_id, row["launch_id"]
            )
            with (
                SingleWriterLock(lease),
                SingleWriterLock(self.tasks.execution_lock(task_id)),
            ):
                saved = json.loads(manifest.read_text(encoding="utf-8"))
                if (not isinstance(saved, dict) or saved.get("launch_id") != row["launch_id"]
                        or saved.get("task_id") != task_id):
                    raise ValueError("旧进程的启动记录与当前任务不匹配")
                atomic_write_json(manifest, {**saved, "status": "superseded"})
                row["exit_acknowledged_at"] = now()
                row["exit_acknowledged_launch_id"] = row["launch_id"]
                row.pop("old_process_may_be_running", None)
                self.tasks.save(row)
            # Acknowledgement prevents a delayed launch; it never changes an
            # unknown platform intent or fabricates a sealed exit receipt.
            self.admission.retire(task_id)
            return row

    def resume(self, task_id, target, workflow, *, continuous=False, attribution_only=False):
        if attribution_only and continuous:
            raise ValueError("归因恢复不能启用持续研究")
        return self._resume(
            task_id,
            lambda workspace, row: self.recovery.command(
                self.tasks.binding(task_id), row, target, workflow,
                **({"attribution_only": True} if attribution_only else {"continuous": True} if continuous else {}),
            ),
        )

    def resume_cli(self, task_id, args, *, attached=False):
        return self._resume(
            task_id,
            lambda workspace, row: self.recovery.cli_command(
                self.tasks.binding(task_id), row, args
            ),
            attached=attached,
        )

    def _resume(self, task_id, plan, *, attached=False):
        with self.lock:
            row = self.tasks.load(task_id)
            require_current_research_contract(row)
            if (
                task_id in self.threads
                or self.admission.is_allocated(task_id)
            ):
                raise ValueError("task is still executing")
            workspace = self.tasks.workspace(task_id)
            manifest, receipt, lease = self.tasks.launch_paths(
                task_id, row["launch_id"]
            )
            with (
                SingleWriterLock(lease),
                SingleWriterLock(self.tasks.execution_lock(task_id)),
            ):
                row = self.reconcile_exit(row, lease_held=True)
                if row["status"] not in {
                    "exited",
                    "execution_unknown",
                    "queued",
                    "cancelled",
                }:
                    raise ValueError("task has no recoverable execution generation")
                saved = json.loads(manifest.read_text(encoding="utf-8"))
                if row["status"] in {"queued", "cancelled"} and (
                    saved.get("status") != "queued" or receipt.exists()
                ):
                    raise ValueError(
                        "unstarted recovery generation has conflicting execution evidence"
                    )
                command, active_workflow = plan(workspace, row)
                self.configuration.verify(self.tasks.configuration(task_id), row)
                atomic_write_json(manifest, {**saved, "status": "superseded"})
                update_stop_flag(self.tasks.stop_path(task_id), False)
            row["recovery_requested"] = True
            row["attached"] = attached
            if task_id in self.pending:
                self.pending.remove(task_id)
            return self.enqueue(row, command, active_workflow)

    def queue_snapshot(self):
        with self.lock:
            return {
                "paused": self.queue_paused,
                "waiting": tuple(self.pending),
                "active": tuple(self.threads),
            }

    def _eligible_pending(self):
        stop = self.tasks.root / "state" / "stop.flag"
        stopped = stop.exists() or stop.is_symlink()
        eligible = []
        for task_id in self.pending:
            task_stop = self.tasks.stop_path(task_id)
            if task_stop.exists() or task_stop.is_symlink():
                continue
            row = self.tasks.load(task_id)
            if (
                row["status"] == "queued"
                and current_research_contract(row)
                and (not self.queue_paused or task_id in self.explicit_pending)
                and (not stopped or row.get("recovery_requested") is True)
            ):
                eligible.append(task_id)
        return eligible

    def retire_if_idle(self):
        with self.lock:
            if self.threads or self._eligible_pending():
                return False
            self.accepting = False
            return True

    def restore_operation(self, task_id, *, attached):
        with self.lock:
            row = self.tasks.load(task_id)
            require_current_research_contract(row)
            if row["status"] != "queued":
                return row
            manifest, receipt, lease = self.tasks.launch_paths(
                task_id, row["launch_id"]
            )
            with SingleWriterLock(lease):
                saved = json.loads(manifest.read_text(encoding="utf-8"))
                if saved.get("status") != "queued" or receipt.exists():
                    raise ValueError("queued operation already has execution evidence")
                row["attached"] = attached
                self.tasks.save(row)
                if task_id not in self.pending:
                    self.pending.append(task_id)
                self.explicit_pending.add(task_id)
            return row

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self.accepting = False
            self._wake.set()
            threads = tuple(self.threads.values())
            for task_id in self.threads:
                update_stop_flag(self.tasks.stop_path(task_id), True)
        try:
            if self._scheduler is not None:
                self._scheduler.join()
            for thread in threads:
                thread.join()
        finally:
            if self._lease is not None:
                self._lease.__exit__(None, None, None)
                self._lease = None
