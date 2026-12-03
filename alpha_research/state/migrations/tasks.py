"""Upgrade task metadata while preserving original launches and workspace evidence."""

from datetime import datetime, timezone
import hashlib
import json
import re

from alpha_research.state.store import atomic_write_json
from alpha_research.state.task_workspace import TASKS_DIR
from alpha_research.state.writer_lock import SingleWriterLock


class TaskSchemaMigration:
    def __init__(self, tasks):
        self.tasks = tasks

    def run(self):
        directory = self.tasks.root / "state" / TASKS_DIR
        if directory.is_symlink():
            raise ValueError("task directory symlink forbidden")
        if not directory.exists():
            return
        for entry in sorted(directory.iterdir()):
            if not re.fullmatch(r"[0-9a-f]{32}", entry.name):
                continue
            workspace = self.tasks.workspace(entry.name)
            path = self.tasks.directory(entry.name) / "task.json"
            if not path.exists():
                continue
            with SingleWriterLock(path.with_suffix(".lock")):
                if path.is_symlink():
                    raise ValueError("task record symlink forbidden")
                raw = path.read_text(encoding="utf-8")
                row = json.loads(raw)
                if row.get("schema_version") == 2:
                    self.tasks.load(entry.name)
                    continue
                if row.get("schema_version") != 1 or row.get("task_id") != entry.name:
                    raise ValueError(
                        "unsupported task schema; original evidence retained"
                    )
                hashes = {}
                for key, name in (
                    ("config", "nastu_quant.json"),
                    ("registry", "model_registry.json"),
                ):
                    source = self.tasks.configuration(entry.name) / name
                    if source.is_symlink() or source.parent.is_symlink():
                        raise ValueError("task configuration symlink forbidden")
                    value = json.loads(source.read_text(encoding="utf-8"))
                    hashes[key + "_sha256"] = hashlib.sha256(
                        json.dumps(
                            value,
                            sort_keys=True,
                            ensure_ascii=False,
                            separators=(",", ":"),
                            allow_nan=False,
                        ).encode("utf-8")
                    ).hexdigest()
                archive = path.with_name("task.before-schema-2.json")
                if archive.exists():
                    if (
                        archive.is_symlink()
                        or json.loads(archive.read_text(encoding="utf-8")) != row
                    ):
                        raise ValueError(
                            "task migration archive conflicts with original evidence"
                        )
                else:
                    atomic_write_json(archive, row)
                migrated = {
                    **row,
                    **hashes,
                    "schema_version": 2,
                    "migrated_at": datetime.now(timezone.utc).isoformat(),
                }
                migrated["revision"] = self.tasks.revision(migrated)
                atomic_write_json(path, migrated)
