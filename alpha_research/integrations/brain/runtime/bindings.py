"""Immutable platform identity and capacity for one admitted execution."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TaskCapacityBinding:
    state_root: Path
    shared_state: Path
    slots: int
    task_id: str | None
    launch_id: str | None
    runtime_id: str
    manual_catalog_only: bool = False

    def __post_init__(self):
        object.__setattr__(self, "state_root", Path(self.state_root).resolve())
        object.__setattr__(self, "shared_state", Path(self.shared_state).resolve())
        if type(self.slots) is not int or not 0 <= self.slots <= 8:
            raise ValueError("task capacity must be between zero and eight")
        if self.slots and (not self.task_id or not self.launch_id):
            raise ValueError("simulation capacity requires an admitted task and launch")
        if not isinstance(self.runtime_id, str) or not self.runtime_id:
            raise ValueError("runtime identity is required")
        if not self.state_root.is_relative_to(self.shared_state.parent):
            raise ValueError("task workspace is outside the account workspace")


@dataclass(frozen=True)
class RuntimeStopToken:
    requested: object
    closing: object

    def exists(self):
        return self.closing.is_set() or self.requested.exists()
