"""Own the Workbench connection to the shared research application."""

import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import RLock

from alpha_research.application.queries.service import QueryService
from alpha_research.application.queries.task_actions import resolve_task_action
from alpha_research.application.task_maintenance import TaskMaintenance
from alpha_research.application.runtime_host import ResearchServiceHost
from alpha_research.integrations.brain.runtime.ledger import SubmissionLedger
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.state.paths import expand_path
from alpha_research.state.store import update_stop_flag
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.state.deletion import LocalDeletionTransaction
from alpha_research.state.workspaces import SharedWorkspaceLease
from alpha_research.state.operation_lock import SubmissionGate
from workbench.platform.catalog import PlatformCatalog


class WorkbenchWorkspace:
    def __init__(self, *, root, arguments, project, transport=None):
        self.root = Path(root).resolve()
        self.arguments = tuple(arguments)
        self.project = Path(project).resolve()
        self.transport = transport
        self.application = None
        self.catalog = None
        self._host = None
        self._lock = RLock()
        self._closed = False

    @staticmethod
    def configured_credentials_available():
        source = os.environ.get("BRAIN_CREDENTIALS_FILE")
        if not source:
            return False
        try:
            return expand_path(source).is_file()
        except (OSError, ValueError):
            return False

    def open(self, credentials=None):
        with self._lock:
            if self._closed:
                raise RuntimeError("workbench workspace is closed")
            if self.application is not None:
                if (
                    credentials is not None
                    and credentials["username"]
                    != self.account.catalog_account
                ):
                    raise ValueError("当前工作区已绑定另一个 BRAIN 账号")
                return self.application
            host = ResearchServiceHost(
                root=self.root,
                arguments=self.arguments,
                project=self.project,
                credentials=credentials,
                transport=self.transport,
            )
            host.__enter__()
            self._host = host
            self.transport = host.transport
            self.application = host.application
            self.catalog = PlatformCatalog(self.transport.account, catalog=host.catalog)
            return self.application

    def replace_credentials(self, credentials):
        with self._lock:
            if self.application is not None:
                self.account.replace_credentials(credentials)

    @property
    def account(self):
        return self.transport.account if self.transport is not None else None

    def queries(self, runtime=None):
        return QueryService(
            root=self.root, tasks=TaskRepository(self.root),
            runtime=self.account if runtime is None else runtime
        )

    @contextmanager
    def read_queries(self, runtime=None):
        """Close status-reader handles before local deletion can move their files."""
        with self._lock:
            yield self.queries(runtime)

    def snapshot(self, **query):
        with self._lock:
            if self.application is not None:
                return self.application.snapshot(**query)
            return self.queries().task_list(self.queue(), **query)

    def slot_status(self):
        with self.read_queries() as queries:
            return queries.slot_status(self.queue())

    def queue(self):
        if self.application is not None:
            return self.application.supervisor.queue_snapshot()
        return {"paused": True, "waiting": (), "active": ()}

    def request_stop(self, task_id, *, expected_launch_id=None, expected_revision=None):
        with self._lock, ExitStack() as stack:
            if self.application is not None:
                if expected_launch_id is None and expected_revision is None:
                    return self.application.stop(task_id)
                return self.application.stop(task_id, expected_launch_id=expected_launch_id,
                                             expected_revision=expected_revision)
            # A generation-bound UI stop must not race another supervisor's
            # resume/launch. The original unversioned compatibility stop
            # remains available for callers using its cross-process contract.
            if expected_revision is not None:
                stack.enter_context(SingleWriterLock(self.root / "state/task-supervisor.lock"))
            tasks = TaskRepository(self.root)
            row = tasks.load(task_id)
            if ((expected_launch_id is not None and row.get("launch_id") != expected_launch_id)
                    or (expected_revision is not None and row.get("revision") != expected_revision)):
                raise ValueError("任务执行代次或状态版本已变化，请刷新")
            if row["status"] not in {"queued", "running", "recovering", "execution_unknown"}:
                raise ValueError("任务已退出")
            update_stop_flag(tasks.stop_path(task_id), True)
            return {"task_id": task_id, "stop_requested": True, "status": row["status"]}

    def rename_task(self, task_id, task_name, *, launch_id, revision):
        """Serialize local metadata edits with task scheduling, without opening the Runtime."""
        with self._lock:
            if self._closed:
                raise RuntimeError("workbench workspace is closed")
            guard = (self.application.supervisor.lock if self.application is not None
                     else SingleWriterLock(self.root / "state/task-supervisor.lock"))
            with guard:
                return TaskRepository(self.root).rename(
                    task_id, task_name, launch_id=launch_id, revision=revision)

    @contextmanager
    def _maintenance(self, task_id, *, deleting_task=False):
        """Exclude dispatch and live connections without starting a Runtime."""
        with self._lock, ExitStack() as stack:
            if self._closed:
                raise RuntimeError("workbench workspace is closed")
            if self.application is not None:
                stack.enter_context(self.application.supervisor.maintenance(task_id, deleting_task=deleting_task))
            else:
                stack.enter_context(SingleWriterLock(self.root / "state/task-supervisor.lock"))
                if self.account is not None:
                    stack.enter_context(self.account.task_maintenance(task_id))
                else:
                    # An independently running Runtime may still be draining
                    # collectors after its research process has exited.
                    stack.enter_context(SingleWriterLock(self.root / "state/brain-runtime.lock"))
            yield

    def delete_task(self, task_id, *, launch_id, revision, action_token=None):
        with self._maintenance(task_id, deleting_task=True):
            queries = self.queries()
            tasks = queries.tasks
            maintenance = TaskMaintenance(tasks)
            if not tasks.exists(task_id):
                with SubmissionGate(self.root / "state"):
                    if LocalDeletionTransaction.finish_pending(
                            self.root, maintenance.task_deletion_key(task_id, launch_id, revision)):
                        return {"deleted": task_id, "task_id": task_id}
                raise ValueError("任务不存在或已删除，请刷新")
            current = tasks.load(task_id)
            if current.get("launch_id") != launch_id or current["revision"] != revision:
                raise ValueError("任务执行代次或状态版本已变化，请刷新")
            binding = tasks.binding(task_id)
            observed = queries.observed_task(current, self.queue()["active"], binding=binding)
            target = resolve_task_action(observed, binding, "delete", action_token=action_token)
            if target is None:
                raise ValueError("任务正在运行，请等待退出后删除")
            ledger = SubmissionLedger(self.root / "state")
            maintenance.delete_task(observed, requires_retention=ledger.requires_retention)
            return {"deleted": target, "task_id": task_id}

    def delete_research(self, campaign_id, task_id=None):
        """Compatibility endpoint for deleting a specific local Campaign."""
        with self._maintenance(task_id):
            maintenance = TaskMaintenance(TaskRepository(self.root))
            with (SharedWorkspaceLease(self.root), SubmissionGate(self.root / "state"),
                  SingleWriterLock(self.root / "state/logs/model_log.lock")):
                if LocalDeletionTransaction.finish_pending(
                        self.root, maintenance.deletion_key(task_id, campaign_id)):
                    return {"deleted": campaign_id, "task_id": task_id}
            try:
                return (maintenance.delete_campaign(task_id, campaign_id) if task_id
                        else maintenance.delete_unassigned_campaign(campaign_id))
            except FileNotFoundError as exc:
                raise ValueError("研究记录不存在或已删除") from exc

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self._host is not None:
            self._host.close()
