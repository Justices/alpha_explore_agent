"""Enforce a task's fixed quota against account-wide unresolved occupancy."""
from alpha_research.state.filesystem import LocalFileSystem


class TaskSimulationCapacity:
    def __init__(self, *, binding, ledger, identity):
        self.binding = binding
        self.ledger = ledger
        self.identity = identity

    def snapshot(self):
        markers = list(self.ledger.pending(self.identity.namespace()))
        own_root = self.binding.state_root / "platform"
        registered = bool(
            self.binding.task_id
            and LocalFileSystem.path(
                self.binding.shared_state
                / "research_tasks"
                / self.binding.task_id
                / "task.json"
            ).is_file()
        )
        own = sum(
            self.ledger.owner(path, marker) == self.binding.task_id
            if registered
            else path.is_relative_to(own_root)
            for path, marker in markers
        )
        return {
            "limit": 8,
            "pending": len(markers),
            "available": max(0, min(8 - len(markers), self.binding.slots - own)),
        }
