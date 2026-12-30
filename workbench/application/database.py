"""PostgreSQL Workbench. Database binding and role selection never come from the browser."""

import json

from alpha_research.application.database import ResearchDatabases
from alpha_research.application.task_composition import open_database_feedback, open_database_reviews
from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.state.postgresql.catalog import catalog_reader
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.postgresql import workbench
from alpha_research.state.postgresql.tasks import TaskQueries
from workbench.persistence.records import (
    WorkbenchRecordConflict, validate_workbench_records,
)


class DatabaseWorkbench:
    def __init__(self, environment=None, *, databases=None):
        self._databases = databases if databases is not None else ResearchDatabases(environment)
        self._owned = databases is None

    @property
    def queue_control(self):
        return self._databases.available("CONTROL")

    def permits(self, role):
        return self._databases.available(role)

    def prestudy_receipt(self, operation_id):
        from alpha_research.state.postgresql.profiles import ProfileStore
        store = ProfileStore(self._database("TASK_READ"), self._databases.binding)
        return store.prestudy_receipt(operation_id)

    @property
    def manual_writable(self):
        return self._databases.available("MANUAL")

    def _database(self, role):
        try:
            if not self._databases.configured:
                raise TaskStorageError("DATABASE_NOT_CONFIGURED")
            if not self._databases.available(role):
                raise TaskStorageError("DATABASE_ACCESS_DENIED")
            return self._databases.role(role)
        except CatalogStorageError as error:
            raise TaskStorageError(error.code) from None

    @property
    def reader(self):
        return TaskQueries(self._database("TASK_READ"))

    def identity(self):
        binding = self._databases.binding
        return binding.account_namespace, binding.origin

    def knowledge(self, *, publish=False):
        from alpha_research.state.postgresql.knowledge import KnowledgeStore

        return KnowledgeStore(self._database("TASK_READ"), self._databases.binding,
                              self._database("PROFILE") if publish else None)

    def catalog(self, key):
        return self.catalog_documents(key)[0]

    def catalog_documents(self, *keys):
        """Read related choices from one bound, repeatable-read catalog snapshot."""
        with catalog_reader(self._database("READ")) as reader:
            return tuple(reader.document(key, choice=True) for key in keys)

    def feedback(self, batch_id):
        return open_database_feedback(batch_id, databases=self._databases)

    def reviews(self, configuration):
        return open_database_reviews(configuration=configuration, databases=self._databases)

    @property
    def cleanup_enabled(self):
        return self._databases.available("CLEANUP")

    def close(self):
        if self._owned:
            self._databases.close()

    def report(self, params):
        if set(params) - {"area", "task", "offset", "limit"} or not params.get("area"):
            raise ValueError("查询参数无效")
        page = self.reader.report(params["area"], task_id=params.get("task") or None,
                                  offset=int(params.get("offset", 0)), limit=int(params.get("limit", 25)))
        binding = self._databases.binding
        return {**page, "area": params["area"], "source": binding.source_type,
                "export": self._databases.available("EXPORT"), "manual": self._databases.available("MANUAL"),
                "cleanup": self._databases.available("CLEANUP")}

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
