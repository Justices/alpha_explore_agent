"""Canonical isolated task workspaces and account-wide platform ledger discovery."""
import re
from pathlib import Path

TASKS_DIR = "research_tasks"


def task_workspace(root, task_id):
    if not isinstance(task_id, str) or not re.fullmatch(r"[0-9a-f]{32}", task_id):
        raise ValueError("invalid research task ID")
    root = Path(root).resolve()
    parts = [root / "state", root / "state" / TASKS_DIR,
             root / "state" / TASKS_DIR / task_id,
             root / "state" / TASKS_DIR / task_id / "workspace"]
    if any(path.is_symlink() for path in parts):
        raise ValueError("research workspace symlink forbidden")
    return parts[-1]


def platform_roots(state):
    state = Path(state)
    yield state / "platform"
    tasks = state / TASKS_DIR
    if tasks.is_symlink():
        raise ValueError("research task directory symlink forbidden")
    if tasks.exists():
        for entry in sorted(tasks.iterdir()):
            if re.fullmatch(r"[0-9a-f]{32}", entry.name):
                workspace = task_workspace(state.parent, entry.name)
                for path in (workspace / "state", workspace / "state" / "platform"):
                    if path.is_symlink():
                        raise ValueError("research platform directory symlink forbidden")
                yield workspace / "state" / "platform"



def task_identity(workspace):
    """Identify a managed workspace from its canonical path, not environment."""
    workspace = Path(workspace).resolve()
    if (workspace.name != "workspace" or len(workspace.parents) < 4
            or workspace.parents[1].name != TASKS_DIR
            or workspace.parents[2].name != "state"):
        return None
    task_id = workspace.parent.name
    parent = workspace.parents[3]
    if task_workspace(parent, task_id) != workspace:
        raise ValueError("invalid managed workspace")
    return parent, task_id


def task_stop_flag(parent, task_id):
    task_workspace(parent, task_id)
    return Path(parent).resolve() / "state" / ("task-" + task_id + ".stop")
