"""Single writer and full-record compare-and-save for control checkpoints."""

from dataclasses import replace
from pathlib import Path
import re

from alpha_research.domain.time import advanced_time
from alpha_research.errors import ResearchControlError
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.orchestration.control.task import ControlTask


class ControlTaskRepository:
    def __init__(self, state_root):
        self.state_root = Path(state_root).resolve()
        self.root = self.state_root / "state/research_v1_1/orchestration"

    def path_for(self, task_id):
        if (
            not isinstance(task_id, str)
            or re.fullmatch(r"[0-9a-f]{32}", task_id) is None
        ):
            raise ResearchControlError("invalid task ID")
        path = self.root / f"{task_id}.json"
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ResearchControlError("control task path is symlinked")
        return path

    def mutation_lock_path(self, task_id):
        return self.path_for(task_id).with_suffix(".write.lock")

    def execution_lock_path(self, task_id):
        return self.path_for(task_id).with_suffix(".execute.lock")

    def load(self, task_id):
        row = read_strict_object(
            self.path_for(task_id),
            "orchestration Task",
            error_type=ResearchControlError,
        )
        if row.get("task_id") != task_id:
            raise ResearchControlError("orchestration record identity/schema mismatch")
        try:
            return ControlTask.from_record(row, revision=fingerprint_json(row))
        except ResearchControlError:
            raise
        except (ValueError, KeyError, TypeError) as exc:
            raise ResearchControlError(
                "control task checkpoint record is invalid"
            ) from exc

    def save(self, task):
        if not isinstance(task, ControlTask):
            raise TypeError("control repository accepts a ControlTask")
        path = self.path_for(task.task_id)
        try:
            with SingleWriterLock(self.mutation_lock_path(task.task_id)):
                if task.revision is None:
                    if path.exists():
                        raise ResearchControlError("task already exists")
                    previous = None
                else:
                    current = self.load(task.task_id)
                    if current.revision != task.revision:
                        raise ResearchControlError("concurrent task update")
                    if (
                        current.workflow != task.workflow
                        or current.request_json != task.request_json
                        or current.created_at != task.created_at
                        or current.trace_json != task.trace_json
                    ):
                        raise ResearchControlError(
                            "immutable control task identity changed"
                        )
                    previous = current.updated_at
                saved = replace(task, updated_at=advanced_time(previous))
                record = saved.record()
                atomic_write_json(path, record)
                return replace(saved, revision=fingerprint_json(record))
        except WriterLockError as exc:
            raise ResearchControlError("another writer is updating this task") from exc
