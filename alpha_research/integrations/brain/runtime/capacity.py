"""Enforce a task's fixed quota against account-wide unresolved occupancy."""


class TaskSimulationCapacity:
    def __init__(self, *, binding, ledger, identity):
        self.binding = binding
        self.ledger = ledger
        self.identity = identity

    def snapshot(self):
        markers = list(self.ledger.pending(self.identity.namespace()))
        own_root = self.binding.state_root / "platform"
        own = sum(path.is_relative_to(own_root) for path, _ in markers)
        return {
            "limit": 8,
            "pending": len(markers),
            "available": max(0, min(8 - len(markers), self.binding.slots - own)),
        }
