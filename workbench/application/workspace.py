"""Own the Workbench connection to the shared research application."""

import os
from pathlib import Path
from threading import RLock

from alpha_research.application.queries.service import QueryService
from alpha_research.application.runtime_host import ResearchServiceHost
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.state.paths import expand_path
from alpha_research.state.store import update_stop_flag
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
                    != self.transport.account.transport.client.catalog_account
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
            self.catalog = PlatformCatalog(self.transport.account)
            return self.application

    def replace_credentials(self, credentials):
        with self._lock:
            if self.application is not None:
                self.transport.account.transport.client.replace_credentials(credentials)

    @property
    def account(self):
        return self.transport.account if self.transport is not None else None

    def queries(self):
        return QueryService(
            root=self.root, tasks=TaskRepository(self.root), runtime=self.account
        )

    def snapshot(self):
        if self.application is not None:
            return self.application.snapshot()
        return self.queries().task_list(self.queue())

    def queue(self):
        if self.application is not None:
            return self.application.supervisor.queue_snapshot()
        return {"paused": True, "waiting": (), "active": ()}

    def request_stop(self, task_id):
        if self.application is not None:
            return self.application.stop(task_id)
        tasks = TaskRepository(self.root)
        row = tasks.load(task_id)
        if row["status"] not in {
            "queued",
            "running",
            "recovering",
            "execution_unknown",
        }:
            raise ValueError("任务已退出")
        update_stop_flag(tasks.stop_path(task_id), True)
        return {"task_id": task_id, "stop_requested": True, "status": row["status"]}

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self._host is not None:
            self._host.close()
