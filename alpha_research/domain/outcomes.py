"""Explicit workflow completion independent of process and Candidate status."""

from dataclasses import dataclass, replace
from enum import StrEnum
import json


class Disposition(StrEnum):
    COMPLETED = "Completed"
    PARTIAL = "Partial"
    STOPPED = "Stopped"
    BLOCKED = "Blocked"
    UNRESOLVED = "Unresolved"
    FAILED = "Failed"


@dataclass(frozen=True)
class WorkflowOutcome:
    workflow: str
    disposition: Disposition
    stop_reason: str
    completed_scope_json: str
    unexamined_scope_json: str
    unresolved_refs: tuple[str, ...]
    candidate_refs: tuple[str, ...]
    budget_json: str
    checkpoint_ref: str | None
    result_json: str

    def __post_init__(self):
        if self.workflow not in {"regular", "super", "optimization"}:
            raise ValueError("unsupported outcome workflow")
        if (
            not isinstance(self.disposition, Disposition)
            or not isinstance(self.stop_reason, str)
            or not self.stop_reason
        ):
            raise ValueError("outcome disposition and reason are required")
        for refs in (self.unresolved_refs, self.candidate_refs):
            if not isinstance(refs, tuple) or any(
                not isinstance(ref, str) or not ref for ref in refs
            ):
                raise ValueError(
                    "outcome references must be immutable nonempty strings"
                )
        if self.disposition == Disposition.COMPLETED and self.unresolved_refs:
            raise ValueError("a completed outcome cannot contain unresolved references")
        for raw in (
            self.completed_scope_json,
            self.unexamined_scope_json,
            self.budget_json,
            self.result_json,
        ):
            value = json.loads(raw)
            if not isinstance(value, (dict, list)):
                raise ValueError("outcome evidence must be structured JSON")
            json.dumps(value, allow_nan=False)

    @classmethod
    def create(
        cls,
        workflow,
        disposition,
        reason,
        *,
        result=None,
        completed_scope=(),
        unexamined_scope=(),
        unresolved_refs=(),
        candidate_refs=(),
        budget=None,
        checkpoint_ref=None,
    ):
        if (
            workflow not in {"regular", "super", "optimization"}
            or not isinstance(reason, str)
            or not reason
        ):
            raise ValueError("workflow outcome requires its identity and stop reason")
        encode = lambda value: json.dumps(value, ensure_ascii=False, allow_nan=False)
        return cls(
            workflow,
            Disposition(disposition),
            reason,
            encode(completed_scope),
            encode(unexamined_scope),
            tuple(unresolved_refs),
            tuple(candidate_refs),
            encode(budget or {}),
            checkpoint_ref,
            encode(result or {}),
        )

    @property
    def result(self):
        return json.loads(self.result_json)

    def with_unresolved(self, refs, reason):
        return replace(
            self,
            disposition=Disposition.UNRESOLVED,
            stop_reason=reason,
            unresolved_refs=tuple(sorted(set(self.unresolved_refs) | set(refs))),
        )

    def to_record(self):
        return {
            "workflow": self.workflow,
            "disposition": self.disposition.value,
            "stop_reason": self.stop_reason,
            "completed_scope": json.loads(self.completed_scope_json),
            "unexamined_scope": json.loads(self.unexamined_scope_json),
            "unresolved_refs": list(self.unresolved_refs),
            "candidate_refs": list(self.candidate_refs),
            "budget_snapshot": json.loads(self.budget_json),
            "checkpoint_ref": self.checkpoint_ref,
            "result": self.result,
        }
