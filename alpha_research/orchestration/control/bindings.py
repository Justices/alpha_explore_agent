"""Bind control tasks to admitted workspaces and exact domain recovery evidence."""

from pathlib import Path

from alpha_research.errors import ResearchControlError
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.task_workspace import task_identity
from alpha_research.orchestration.tasks.repository import TaskRepository


class ControlTaskBindings:
    def __init__(self, tasks, events):
        self.tasks = tasks
        self.events = events
        self.managed_tasks = TaskRepository(tasks.state_root)

    def workspace_for(self, task_id):
        task = self.tasks.load(task_id)
        if task.execution_workspace is None:
            return self.tasks.state_root
        workspace = (self.tasks.state_root / task.execution_workspace).resolve()
        identity = task_identity(workspace)
        if identity is None or identity[0] != self.tasks.state_root:
            raise ResearchControlError(
                "execution workspace is outside the control-plane root"
            )
        return workspace

    def bind_execution_workspace(self, task_id, workspace):
        workspace = Path(workspace).resolve()
        identity = task_identity(workspace)
        if identity is None or identity[0] != self.tasks.state_root:
            raise ResearchControlError(
                "execution workspace has no managed task binding"
            )
        admitted = self.managed_tasks.load(identity[1])
        if admitted["status"] != "running" or admitted["active_args"][:2] != [
            "orchestration-local-pilot-regular",
            task_id,
        ]:
            raise ResearchControlError(
                "admitted launch does not own this control-plane task"
            )
        task = self.tasks.load(task_id).bind_workspace(
            str(workspace.relative_to(self.tasks.state_root))
        )
        saved = self.tasks.save(task)
        self.events.transitioned(saved)
        return saved.record()

    def bind_research_identity(self, task_id, research_id):
        task = self.tasks.load(task_id)
        changed = task.bind_research(research_id)
        if changed == task:
            return task.record()
        saved = self.tasks.save(changed)
        self.events.transitioned(saved)
        self.events.emit(
            saved, "research.identity_bound", payload={"research_id": research_id}
        )
        return saved.record()

    def bind_recovery_target(self, task_id, kind, reference):
        task = self.tasks.load(task_id)
        original = Path(reference).expanduser().absolute()
        if any(path.is_symlink() for path in (original, *original.parents)):
            raise ResearchControlError("recovery target cannot be a symlink")
        path = original.resolve()
        if not path.is_relative_to(self.workspace_for(task_id)) or not path.exists():
            raise ResearchControlError(
                "recovery target must exist under the configured state root"
            )
        if kind == "regular_batch":
            if not path.is_dir() or not (path / "simulation_intent.json").is_file():
                raise ResearchControlError(
                    "Regular recovery target must be a batch directory with an intent"
                )
        else:
            intent = read_strict_object(
                path, "simulation intent", error_type=ResearchControlError
            )
            if intent.get("workflow") != task.workflow:
                raise ResearchControlError(
                    "simulation intent workflow does not match task"
                )
        saved = self.tasks.save(task.bind_recovery(kind, str(path)))
        self.events.transitioned(saved)
        self.events.emit(
            saved,
            "recovery.target_bound",
            payload={"kind": kind, "target_ref": str(path)},
        )
        return saved.record()
