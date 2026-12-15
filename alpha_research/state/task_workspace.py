"""Canonical isolated task workspaces and account-wide platform ledger discovery."""

import re
from pathlib import Path
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.workspaces import WorkspaceRegistry, task_directory

TASKS_DIR = "research_tasks"


def platform_roots(state):
    state = Path(state)
    seen = {state / "platform"}
    yield state / "platform"
    tasks = state / TASKS_DIR
    if LocalFileSystem.path(tasks).is_symlink():
        raise ValueError("research task directory symlink forbidden")
    if LocalFileSystem.path(tasks).exists():
        for entry in sorted(LocalFileSystem.iterdir(tasks)):
            if re.fullmatch(r"[0-9a-f]{32}", entry.name):
                workspace = WorkspaceRegistry(state.parent).load(entry.name).root
                for path in (workspace / "state", workspace / "state" / "platform"):
                    if LocalFileSystem.path(path).is_symlink():
                        raise ValueError(
                            "research platform directory symlink forbidden"
                        )
                platform = workspace / "state" / "platform"
                if platform not in seen:
                    seen.add(platform)
                    yield platform


def task_identity(workspace):
    """Identify a managed workspace from its canonical path, not environment."""
    workspace = LocalFileSystem.resolve(workspace)
    if (
        workspace.name != "workspace"
        or len(workspace.parents) < 4
        or workspace.parents[1].name != TASKS_DIR
        or workspace.parents[2].name != "state"
    ):
        return None
    task_id = workspace.parent.name
    parent = workspace.parents[3]
    if WorkspaceRegistry(parent).load(task_id).root != workspace:
        raise ValueError("invalid managed workspace")
    return parent, task_id


def task_stop_flag(parent, task_id):
    task_directory(parent, task_id)
    return Path(parent).resolve() / "state" / ("task-" + task_id + ".stop")
