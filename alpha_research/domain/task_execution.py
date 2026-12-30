"""Optimistic task transitions and the worker capability for a single database generation."""

from dataclasses import dataclass, field
from uuid import UUID

from alpha_research.domain.research_contract import require_current_research_contract


DATABASE_REPORTS = (
    "tasks", "events", "usage", "cases", "batches", "simulations", "pending", "reviews",
    "latest", "profiles", "diagnostics", "plans", "datasets", "fields", "scopes", "themes", "operators",
)


@dataclass(frozen=True)
class ResearchExit:
    """The worker reports why it returned. Only a drained session can settle the task."""

    reason: str = "research finished"
    unresolved_refs: tuple[str, ...] = ()
    failed: bool = False
    stop_id: str | None = None

    @classmethod
    def from_stop(cls, stop):
        return cls(stop["reason_code"], stop_id=stop["stop_id"])

    def settlement(self, snapshot):
        refs = list(dict.fromkeys((*self.unresolved_refs, *snapshot.get("obligation_refs", ()))))
        if snapshot.get("stop_requested_at"):
            return "stopped", "user requested stop", refs
        if self.failed:
            return "unresolved", self.reason, refs
        stop = snapshot.get("research_stop")
        if self.stop_id and (not stop or self.stop_id != stop["stop_id"]):
            return "unresolved", "STOP_EVIDENCE_MISMATCH", [self.stop_id, *refs]
        if refs or (snapshot["unsettled"] and not stop):
            return "unresolved", "outstanding evidence", refs
        if stop:
            return "partial" if snapshot["unsettled"] else "completed", stop["reason_code"], []
        return "completed", self.reason, []


class TaskStorageError(RuntimeError):
    def __init__(self, code, sqlstate=None, *, conflict_id=None, pending=()):
        super().__init__(code)
        self.code = code
        self.sqlstate = sqlstate
        self.conflict_id = conflict_id
        self.pending = tuple(pending)

    def recovery_details(self):
        """Only identifiers for the specific recovery action, never driver diagnostics."""
        if self.code == "RUNTIME_UNCONFIRMED" and self.pending:
            return {"pending": self.pending}
        if self.code == "TRANSPORT_CONFLICT" and self.conflict_id:
            return {"conflict_id": self.conflict_id}
        return {}


class IncompleteScope(TaskStorageError):
    def __init__(self, unresolved):
        super().__init__("REGULAR_SCOPE_UNRESOLVED")
        self.unresolved = unresolved


class DuplicateResearch(TaskStorageError):
    """A rejected new operation, never an acceptance receipt for the existing task."""

    def __init__(self, operation_id, existing_task_id):
        super().__init__("DUPLICATE_RESEARCH")
        self.operation_id = operation_id
        self.existing_task_id = existing_task_id

    def recovery_details(self):
        return {"operation_id": self.operation_id, "existing_task_id": self.existing_task_id}


def required_id(value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("Missing execution identity")
    return value


def current_revision(snapshot):
    require_current_research_contract({"research_contract_version": snapshot.get("contract_version")})
    return {
        "task_id": required_id(snapshot["task_id"]),
        "launch_id": required_id(snapshot["launch_id"]),
        "revision": required_id(snapshot["revision"]),
        "session_revision": snapshot.get("session_revision"),
        "contract_version": snapshot["contract_version"],
    }


@dataclass(frozen=True)
class ExecutionGrant:
    task_id: str
    launch_id: str
    research_id: str
    execution_id: str | None
    contract_version: int
    lease: UUID = field(repr=False)

    @classmethod
    def from_session(cls, snapshot, lease):
        revision = current_revision(snapshot)
        if (snapshot.get("mode") == "profile" and snapshot.get("slots") == 0
                and snapshot.get("launch_status") == "running" and not snapshot.get("execution_id")
                and isinstance(lease, UUID)):
            return cls(revision["task_id"], revision["launch_id"], required_id(snapshot["research_id"]),
                       None, revision["contract_version"], lease)
        if snapshot.get("session_status") != "running" or snapshot.get("launch_status") != "running":
            raise ValueError("A running session is required")
        if not isinstance(lease, UUID):
            raise ValueError("Missing lease")
        return cls(revision["task_id"], revision["launch_id"],
                   required_id(snapshot["research_id"]), required_id(snapshot["execution_id"]),
                   revision["contract_version"], lease)


@dataclass(frozen=True)
class TaskRegistration:
    spec: dict
    request: dict
    configuration: dict
    policy: dict
