"""PostgreSQL Workbench. Database binding and role selection never come from the browser."""

import json
import os
from threading import Lock

from alpha_research.application.database import open_database
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.postgresql import workbench
from alpha_research.state.postgresql.tasks import TaskQueries
from workbench.persistence.records import (
    WorkbenchRecordConflict, validate_workbench_records,
)


class DatabaseWorkbench:
    def __init__(self, environment=None):
        config = os.environ if environment is None else environment
        self._env = {k: v for k, v in config.items() if k.startswith("ALPHA_RESEARCH_DB_")}
        self._binding = None
        self._pools = {}
        self._lock = Lock()

    def _available(self, role):
        return bool(self._env.get(f"ALPHA_RESEARCH_DB_{role}_DSN"))

    @property
    def manual_writable(self):
        return self._available("MANUAL")

    def _database(self, role):
        if "ALPHA_RESEARCH_DB_PROJECT" not in self._env:
            raise TaskStorageError("DATABASE_NOT_CONFIGURED")
        if not self._available(role):
            raise TaskStorageError("DATABASE_ACCESS_DENIED")
        with self._lock:
            if role not in self._pools:
                self._binding, database = open_database(role, self._env)
                self._pools[role] = database
            return self._pools[role]

    @property
    def reader(self):
        return TaskQueries(self._database("TASK_READ"))

    def identity(self):
        return self._env["ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE"], self._env["ALPHA_RESEARCH_DB_ORIGIN"]

    def knowledge(self, *, publish=False):
        from alpha_research.state.postgresql.knowledge import KnowledgeStore

        return KnowledgeStore(self._database("TASK_READ"), self._binding,
                              self._database("PROFILE") if publish else None)

    def catalog(self, key):
        from alpha_research.state.postgresql.catalog import CatalogQueries

        with self._database("READ").transaction(readonly=True) as session:
            return CatalogQueries(session).document(key, choice=True)

    @property
    def cleanup_enabled(self):
        return self._available("CLEANUP")

    def close(self):
        with self._lock:
            for pool in self._pools.values():
                pool.close()
            self._pools.clear()

    def report(self, params):
        if set(params) - {"area", "task", "offset", "limit"} or not params.get("area"):
            raise ValueError("查询参数无效")
        queries = TaskQueries(self._database("TASK_READ"))
        page = queries.report(params["area"], task_id=params.get("task") or None,
                              offset=int(params.get("offset", 0)), limit=int(params.get("limit", 25)))
        return {**page, "area": params["area"], "source": self._env["ALPHA_RESEARCH_DB_SOURCE"],
                "export": self._available("EXPORT"), "manual": self._available("MANUAL"),
                "cleanup": self._available("CLEANUP")}

    def export(self, identity):
        if identity == "manual":
            return workbench.read_manual(self._database("TASK_READ"))
        return workbench.export_evidence(self._database("EXPORT"), identity)

    def read(self):
        raw, etag = workbench.read_manual(self._database("TASK_READ"))
        return validate_workbench_records(json.loads(raw)), etag

    def save(self, request, revision):
        validate_workbench_records(request)
        try:
            etag = workbench.save_manual(self._database("MANUAL"), request, revision)
        except TaskStorageError as error:
            if error.code == "TASK_CHANGED":
                raise WorkbenchRecordConflict("研究记录已被其他窗口修改，请刷新后重新编辑") from None
            raise
        return {"saved": True, "case_count": len(request["cases"]), "alpha_count": len(request["alphas"])}, etag

    def remove(self, request):
        if (not isinstance(request, dict) or request.get("confirm") is not True or not request.get("task_id")
                or set(request) != {"task_id", "revision", "launch_id", "contract_version", "confirm"}):
            raise ValueError("请先核对并确认删除任务")
        database = self._database("CLEANUP")
        receipt = workbench.delete_task(database, request)
        try:
            return {**receipt, **workbench.cleanup(database, request["task_id"]), "deleted": True}
        except TaskStorageError:
            return {**receipt, "deleted": True}
