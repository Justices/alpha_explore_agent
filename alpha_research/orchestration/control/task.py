"""Immutable control-task state and named checkpoint transitions."""

from dataclasses import dataclass, replace
import json
import re

from alpha_research.domain.time import advanced_time
from alpha_research.errors import ResearchControlError
from alpha_research.state.fingerprint import fingerprint_json

WORKFLOWS = ("regular", "super", "optimization")
STEPS = ("validate", "execute", "qualify", "collect")
TERMINAL = {"COMPLETED", "BLOCKED", "FAILED", "CANCELLED"}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


@dataclass(frozen=True)
class ControlBudget:
    limit: int
    used: int = 0
    reserved: int = 0

    def __post_init__(self):
        if (
            any(type(v) is not int for v in (self.limit, self.used, self.reserved))
            or self.limit < 1
            or self.used < 0
            or self.reserved not in (0, 1)
            or self.used + self.reserved > self.limit
        ):
            raise ResearchControlError("control execution budget is invalid")

    def reserve(self):
        if self.reserved or self.used >= self.limit:
            raise ResearchControlError("control execution budget is exhausted")
        return replace(self, reserved=1)

    def settle(self):
        if self.reserved != 1:
            raise ResearchControlError("checkpoint has no reserved execution")
        return replace(self, used=self.used + 1, reserved=0)

    def record(self):
        return {"limit": self.limit, "used": self.used, "reserved": self.reserved}


@dataclass(frozen=True)
class StepCheckpoint:
    name: str
    status: str = "PENDING"
    outcome_json: str = "null"

    def __post_init__(self):
        if self.name not in STEPS or self.status not in {
            "PENDING",
            "RUNNING",
            "DONE",
            "BLOCKED",
        }:
            raise ResearchControlError("invalid control checkpoint")
        if self.status == "DONE" and not isinstance(self.outcome, dict):
            raise ResearchControlError(
                "completed checkpoint requires its durable outcome"
            )

    @property
    def outcome(self):
        return json.loads(self.outcome_json)


@dataclass(frozen=True)
class ControlTask:
    task_id: str
    workflow: str
    request_json: str
    checkpoints: tuple[StepCheckpoint, ...]
    budget: ControlBudget
    created_at: str
    updated_at: str
    status: str = "CREATED"
    result_json: str = "null"
    failure_json: str = "null"
    recovery_target_json: str = "null"
    recovery_history_json: str = "[]"
    research_identity_json: str = "null"
    execution_workspace: str | None = None
    reconciliation_json: str = "null"
    trace_json: str = "null"
    revision: str | None = None

    def __post_init__(self):
        if (
            not isinstance(self.task_id, str)
            or re.fullmatch(r"[0-9a-f]{32}", self.task_id) is None
        ):
            raise ResearchControlError("invalid task ID")
        if (
            self.workflow not in WORKFLOWS
            or self.status not in {"CREATED", "RUNNING"} | TERMINAL
        ):
            raise ResearchControlError("invalid control task workflow or status")
        request = self.request
        if (
            not isinstance(request, dict)
            or not isinstance(request.get("objective"), str)
            or not request["objective"].strip()
        ):
            raise ResearchControlError("objective is required")
        if self.workflow == "optimization" and not request.get("alpha_id"):
            raise ResearchControlError("optimization requires source Alpha ID")
        if tuple(item.name for item in self.checkpoints) != STEPS:
            raise ResearchControlError("control checkpoint sequence changed")
        if self.status == "COMPLETED" and (
            any(item.status != "DONE" for item in self.checkpoints)
            or self.budget.reserved
        ):
            raise ResearchControlError("completed task has unresolved checkpoints")

    @property
    def request(self):
        return json.loads(self.request_json)

    @property
    def request_sha256(self):
        return fingerprint_json(self.request)

    @property
    def failure(self):
        return json.loads(self.failure_json)

    @property
    def recovery_target(self):
        return json.loads(self.recovery_target_json)

    @property
    def research_identity(self):
        return json.loads(self.research_identity_json)

    def checkpoint(self, name):
        return self.checkpoints[STEPS.index(name)]

    def checkpoint_outcomes(self):
        return {
            item.name: item.outcome
            for item in self.checkpoints
            if item.outcome is not None
        }

    def _replace_checkpoint(self, checkpoint, **changes):
        return replace(
            self,
            checkpoints=tuple(
                checkpoint if row.name == checkpoint.name else row
                for row in self.checkpoints
            ),
            **changes,
        )

    def begin_step(self, step):
        checkpoint = self.checkpoint(step)
        if self.status in TERMINAL or checkpoint.status != "PENDING":
            raise ResearchControlError("only a pending checkpoint can begin")
        if any(row.status != "DONE" for row in self.checkpoints[: STEPS.index(step)]):
            raise ResearchControlError("preceding checkpoints are incomplete")
        return self._replace_checkpoint(
            replace(checkpoint, status="RUNNING"),
            status="RUNNING",
            budget=self.budget.reserve() if step == "execute" else self.budget,
        )

    def defer_before_dispatch(self, step):
        """Release only a checkpoint whose executor has never been invoked."""
        checkpoint = self.checkpoint(step)
        if self.status != "RUNNING" or checkpoint.status != "RUNNING":
            raise ResearchControlError(
                "only an undispatched running checkpoint can defer"
            )
        return self._replace_checkpoint(
            replace(checkpoint, status="PENDING"),
            budget=replace(self.budget, reserved=0)
            if step == "execute"
            else self.budget,
        )

    def complete_step(self, step, outcome, *, reconciliation=None):
        checkpoint = self.checkpoint(step)
        if checkpoint.status != "RUNNING" or (
            self.status != "RUNNING" and reconciliation is None
        ):
            raise ResearchControlError("only a running checkpoint can complete")
        if not isinstance(outcome, dict):
            raise ResearchControlError("checkpoint outcome must be a JSON object")
        return self._replace_checkpoint(
            StepCheckpoint(step, "DONE", _json(outcome)),
            status="RUNNING",
            failure_json="null",
            budget=self.budget.settle() if step == "execute" else self.budget,
            reconciliation_json=_json(reconciliation)
            if reconciliation is not None
            else self.reconciliation_json,
        )

    def block(self, step, reason):
        if (
            step not in STEPS
            or self.status == "COMPLETED"
            or self.checkpoint(step).status == "DONE"
        ):
            raise ResearchControlError("invalid control task failure")
        return replace(
            self, status="BLOCKED", failure_json=_json({"step": step, "reason": reason})
        )

    def complete(self):
        if (
            any(row.status != "DONE" for row in self.checkpoints)
            or self.budget.reserved
        ):
            raise ResearchControlError("control task has unfinished work")
        return replace(
            self,
            status="COMPLETED",
            result_json=self.checkpoint("collect").outcome_json,
        )

    def bind_research(self, research_id):
        if self.status != "RUNNING" or self.checkpoint("execute").status != "RUNNING":
            raise ResearchControlError(
                "research identity can only be bound during execute"
            )
        prefix = (
            "regular:campaign:" if self.workflow == "regular" else self.workflow + ":"
        )
        if (
            not isinstance(research_id, str)
            or re.fullmatch(re.escape(prefix) + r"[0-9a-f]{32}", research_id) is None
        ):
            raise ResearchControlError(
                "domain Research ID does not match workflow identity"
            )
        if self.research_identity is not None:
            if self.research_identity["research_id"] != research_id:
                raise ResearchControlError(
                    "different domain Research ID already bound to task"
                )
            return self
        return replace(
            self,
            research_identity_json=_json(
                {
                    "research_id": research_id,
                    "workflow": self.workflow,
                    "bound_at": advanced_time(),
                }
            ),
        )

    def bind_workspace(self, reference):
        if self.status != "CREATED" or self.execution_workspace not in (
            None,
            reference,
        ):
            raise ResearchControlError(
                "execution workspace must be fixed before execution"
            )
        return replace(self, execution_workspace=reference)

    def bind_recovery(self, kind, reference):
        if self.status != "RUNNING" or self.checkpoint("execute").status != "RUNNING":
            raise ResearchControlError(
                "recovery target can only be bound during execute"
            )
        expected = (
            "regular_batch" if self.workflow == "regular" else "simulation_intent"
        )
        if kind != expected:
            raise ResearchControlError("recovery target kind does not match workflow")
        target = {"kind": kind, "ref": reference, "bound_at": advanced_time()}
        history = json.loads(self.recovery_history_json)
        if not history or history[-1]["ref"] != reference:
            history.append(target)
        return replace(
            self,
            recovery_target_json=_json(target),
            recovery_history_json=_json(history),
        )

    def record(self):
        record = {
            "schema_version": 1,
            "task_id": self.task_id,
            "workflow": self.workflow,
            "request": self.request,
            "request_sha256": self.request_sha256,
            "status": self.status,
            "steps": {row.name: row.status for row in self.checkpoints},
            "checkpoints": self.checkpoint_outcomes(),
            "budget": self.budget.record(),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "result": json.loads(self.result_json),
            "failure": self.failure,
            "recovery_target": self.recovery_target,
        }
        for name, value in (
            ("trace", json.loads(self.trace_json)),
            ("research_identity", self.research_identity),
            ("execution_workspace", self.execution_workspace),
            ("reconciliation", json.loads(self.reconciliation_json)),
        ):
            if value is not None:
                record[name] = value
        if self.recovery_history_json != "[]":
            record["recovery_target_history"] = json.loads(self.recovery_history_json)
        return record

    @classmethod
    def from_record(cls, record, *, revision=None):
        if (
            type(record.get("schema_version")) is not int
            or record["schema_version"] != 1
        ):
            raise ResearchControlError("orchestration record identity/schema mismatch")
        if record.get("request_sha256") != fingerprint_json(record.get("request")):
            raise ResearchControlError("orchestration request was changed")
        if (
            not isinstance(record.get("steps"), dict)
            or set(record["steps"]) != set(STEPS)
            or not isinstance(record.get("checkpoints"), dict)
            or set(record["checkpoints"]) - set(STEPS)
        ):
            raise ResearchControlError("control checkpoint sequence changed")
        return cls(
            task_id=record["task_id"],
            workflow=record["workflow"],
            request_json=_json(record["request"]),
            checkpoints=tuple(
                StepCheckpoint(
                    step, record["steps"][step], _json(record["checkpoints"].get(step))
                )
                for step in STEPS
            ),
            budget=ControlBudget(**record["budget"]),
            created_at=record["created_at"],
            updated_at=record["updated_at"],
            status=record["status"],
            result_json=_json(record.get("result")),
            failure_json=_json(record.get("failure")),
            recovery_target_json=_json(record.get("recovery_target")),
            recovery_history_json=_json(record.get("recovery_target_history", [])),
            research_identity_json=_json(record.get("research_identity")),
            execution_workspace=record.get("execution_workspace"),
            reconciliation_json=_json(record.get("reconciliation")),
            trace_json=_json(record.get("trace")),
            revision=revision,
        )
