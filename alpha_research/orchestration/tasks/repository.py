"""Current task records, isolated workspaces and launch manifests."""

import json
import hashlib
from datetime import datetime, timezone
from pathlib import Path
import re

from alpha_research.domain.tasks import task_display_name
from alpha_research.state.launch_lifecycle import lifecycle_paths
from alpha_research.state.store import atomic_write_json
from alpha_research.state.task_workspace import TASKS_DIR
from alpha_research.state.workspaces import WorkspaceRegistry, task_directory
from alpha_research.state.writer_lock import SingleWriterLock


class TaskRepository:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def workspace(self, task_id):
        return self.binding(task_id).root

    def binding(self, task_id):
        return WorkspaceRegistry(self.root).load(task_id)

    def directory(self, task_id):
        return task_directory(self.root, task_id)

    def configuration(self, task_id):
        return self.binding(task_id).configuration

    def execution_lock(self, task_id):
        return self.binding(task_id).execution_lock

    def exists(self, task_id):
        return (self.directory(task_id) / "task.json").is_file()

    def load(self, task_id):
        path = self.directory(task_id) / "task.json"
        if path.is_symlink():
            raise ValueError("task record symlink forbidden")
        row = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(row, dict)
            or row.get("task_id") != task_id
            or row.get("schema_version") != 2
            or row.get("revision") != self.revision(row)
        ):
            raise ValueError("task record identity or schema is invalid")
        return row

    def save(self, row):
        task_id = row["task_id"]
        path = self.directory(task_id) / "task.json"
        with SingleWriterLock(path.with_suffix(".lock")):
            expected = row.get("revision")
            if path.exists():
                if self.load(task_id)["revision"] != expected:
                    raise ValueError("task was changed by another writer")
            elif expected is not None:
                raise ValueError("task disappeared before save")
            elif self.binding(task_id).retained_evidence:
                raise ValueError("任务已删除，不能覆盖原回测证据")
            updated = {
                **row,
                "schema_version": 2,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            updated["revision"] = self.revision(updated)
            atomic_write_json(path, updated)
            row.update(updated)

    def rename(self, task_id, name, *, launch_id, revision):
        name = task_display_name(name)
        row = self.load(task_id)
        if (not launch_id or not revision or row.get("launch_id") != launch_id
                or row["revision"] != revision):
            raise ValueError("任务执行代次或状态版本已变化，请刷新")
        if row.get("task_name") != name:
            row["task_name"] = name
            self.save(row)
        return {"task_id": task_id, "task_name": name, "revision": row["revision"]}

    @staticmethod
    def revision(row):
        value = {key: value for key, value in row.items() if key != "revision"}
        return hashlib.sha256(
            json.dumps(
                value,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()

    def list(self):
        directory = self.root / "state" / TASKS_DIR
        if directory.is_symlink():
            raise ValueError("task directory symlink forbidden")
        if not directory.exists():
            return []
        return [
            self.load(item.name)
            for item in sorted(directory.iterdir())
            if re.fullmatch(r"[0-9a-f]{32}", item.name)
            and (item / "task.json").is_file()
        ]

    def stop_path(self, task_id):
        self.workspace(task_id)  # Validate the identifier and path boundary.
        return self.root / "state" / ("task-" + task_id + ".stop")

    def logs(self, task_id):
        return self.workspace(task_id) / "state" / "logs" / "workbench"

    def launch_paths(self, task_id, launch_id):
        return lifecycle_paths(self.logs(task_id), launch_id)

    def arguments(self, task_id):
        workspace = self.workspace(task_id)
        configuration = self.configuration(task_id)
        return [
            "--state-root",
            str(workspace),
            "--config",
            str(configuration / "nastu_quant.json"),
            "--registry",
            str(configuration / "model_registry.json"),
        ]

    def operation(self, operation_id):
        if self.binding(operation_id).retained_evidence:
            raise ValueError("任务已删除，原回测证据仍保留，不能重新使用该操作编号")
        path = self.root / "state" / "research_operations" / (operation_id + ".json")
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("operation receipt symlink forbidden")
        if not path.exists():
            return None
        saved = json.loads(path.read_text(encoding="utf-8"))
        if (
            saved.get("schema_version") != 1
            or saved.get("task_id") != operation_id
            or saved.get("request_sha256") != self.revision(saved["request"])
        ):
            raise ValueError("operation receipt identity or request digest is invalid")
        return saved

    def reserve_operation(self, operation_id, request, configuration):
        self.workspace(operation_id)
        path = self.root / "state" / "research_operations" / (operation_id + ".json")
        with SingleWriterLock(path.with_suffix(".lock")):
            existing = self.operation(operation_id)
            if existing is not None:
                if existing["request"] != request:
                    raise ValueError("operation ID belongs to another request")
                return existing
            receipt = {
                "schema_version": 1,
                "task_id": operation_id,
                "request": request,
                "request_sha256": self.revision(request),
                "configuration": configuration,
                "accepted_at": datetime.now(timezone.utc).isoformat(),
            }
            atomic_write_json(path, receipt)
            return receipt
