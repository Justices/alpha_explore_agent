"""The immutable state transitions of one admitted research execution."""

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol
import re

from alpha_research.domain.requests import (
    ResearchRequest,
    RecoveryRequest,
    RegularRequest,
    SuperRequest,
    OptimizationRequest,
    request_record,
)
from alpha_research.domain.policy import ResearchPolicySnapshot
from alpha_research.domain.outcomes import WorkflowOutcome, Disposition


@dataclass(frozen=True)
class ResearchIdentity:
    research_id: str
    execution_id: str
    task_id: str
    launch_id: str
    runtime_id: str
    workspace: Path

    def __post_init__(self):
        if not isinstance(self.research_id, str) or not self.research_id.strip():
            raise ValueError("research identity is required")
        for value in (self.execution_id, self.task_id, self.launch_id, self.runtime_id):
            if (
                not isinstance(value, str)
                or re.fullmatch(r"[0-9a-f]{32}", value) is None
            ):
                raise ValueError("research execution identity is invalid")
        object.__setattr__(self, "workspace", Path(self.workspace).resolve())


@dataclass(frozen=True)
class SessionView:
    identity: ResearchIdentity
    request: ResearchRequest
    policy: ResearchPolicySnapshot
    slots: int
    stop_requested: bool


class ResearchWorkflow(Protocol):
    def execute(self, session: SessionView) -> WorkflowOutcome: ...
    def resume(
        self, session: SessionView, request: RecoveryRequest
    ) -> WorkflowOutcome: ...


@dataclass(frozen=True)
class ResearchSession:
    identity: ResearchIdentity
    request: ResearchRequest
    policy: ResearchPolicySnapshot
    slots: int
    policy_ref: Path
    state: str = "Prepared"
    stop_requested: bool = False
    outcome: WorkflowOutcome | None = None
    revision: str | None = None

    def __post_init__(self):
        if type(self.slots) is not int or not 1 <= self.slots <= 8:
            raise ValueError("research session requires its full admitted allocation")
        if not isinstance(
            self.request, (RegularRequest, SuperRequest, OptimizationRequest)
        ):
            raise ValueError("research session requires an immutable workflow request")
        terminal = {value.value for value in Disposition}
        if self.state not in {"Prepared", "Running", "Draining"} | terminal:
            raise ValueError("invalid research session state")
        if (self.state in terminal) != (self.outcome is not None):
            raise ValueError("only terminal sessions carry a final outcome")
        if self.outcome is not None and (
            self.outcome.workflow != self.request.workflow
            or self.outcome.disposition.value != self.state
        ):
            raise ValueError("session outcome identity or state differs")

    @property
    def view(self):
        return SessionView(
            self.identity, self.request, self.policy, self.slots, self.stop_requested
        )

    def begin(self):
        if self.state != "Prepared":
            raise ValueError("a research execution can begin only once")
        return replace(self, state="Running")

    def request_stop(self):
        if self.state not in {"Running", "Draining"}:
            raise ValueError("only an active session can observe a stop")
        return replace(self, stop_requested=True)

    def drain(self):
        if self.state != "Running":
            raise ValueError("only a running session can drain")
        return replace(self, state="Draining")

    def finish(self, outcome):
        if self.state != "Draining" or not isinstance(outcome, WorkflowOutcome):
            raise ValueError("session must drain before recording its outcome")
        if outcome.workflow != self.request.workflow:
            raise ValueError("workflow outcome belongs to another session")
        if outcome.disposition == Disposition.COMPLETED and outcome.unresolved_refs:
            raise ValueError("unresolved evidence cannot be declared completed")
        return replace(self, state=outcome.disposition.value, outcome=outcome)

    def to_record(self):
        identity = self.identity
        return {
            "schema_version": 1,
            "execution_id": identity.execution_id,
            "research_id": identity.research_id,
            "task_id": identity.task_id,
            "launch_id": identity.launch_id,
            "runtime_id": identity.runtime_id,
            "workspace": str(identity.workspace),
            "request": request_record(self.request),
            "policy_sha256": self.policy.sha256,
            "policy_ref": str(self.policy_ref),
            "slots": self.slots,
            "state": self.state,
            "stop_requested": self.stop_requested,
            "outcome": self.outcome.to_record() if self.outcome else None,
            "revision": self.revision,
        }
