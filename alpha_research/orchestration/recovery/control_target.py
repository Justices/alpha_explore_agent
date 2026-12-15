"""Verified control-plane ownership of one recoverable execution artifact."""

from dataclasses import dataclass
from pathlib import Path

from alpha_research.orchestration.recovery.contracts import RecoveryError


@dataclass(frozen=True)
class ControlRecoveryTarget:
    task_id: str
    workflow: str
    reference: Path
    kind: str
    step: str = "execute"

    @classmethod
    def load(
        cls,
        orchestrator,
        task_id,
        workspace,
        *,
        expected_workflow=None,
        saved_pilot=False,
    ):
        task = orchestrator.load(task_id)
        if (orchestrator.bindings.workspace_for((task)["task_id"]) != Path(workspace).resolve()):
            raise RecoveryError("control task belongs to another execution workspace")
        local_pilot = (task.get("checkpoints", {}).get("validate") or {}).get(
            "mode"
        ) == "supervised_local_real_pilot"
        if local_pilot != saved_pilot:
            raise RecoveryError(
                "Local Regular Pilot requires offline saved-review recovery"
            )
        workflow = task.get("workflow")
        if expected_workflow is not None and workflow != expected_workflow:
            raise RecoveryError(
                "orchestration task workflow does not match the requested workflow"
            )
        if (
            task.get("status") != "BLOCKED"
            or (task.get("failure") or {}).get("step") != "execute"
            or task.get("steps", {}).get("execute") != "RUNNING"
        ):
            raise RecoveryError("only a blocked execute step can use workflow recovery")
        target = task.get("recovery_target") or {}
        kind = "regular_batch" if workflow == "regular" else "simulation_intent"
        if not target.get("ref") or target.get("kind") != kind:
            raise RecoveryError("task recovery target kind does not match its workflow")
        request = task["request"]
        if workflow == "regular":
            if (
                type(request.get("max_batches", 1)) is not int
                or not 1 <= request.get("max_batches", 1) <= 20
            ):
                raise RecoveryError("Regular Campaign recovery budget is invalid")
            if not request.get("objective") or not request.get("region"):
                raise RecoveryError(
                    "Regular task lacks objective or Region for reconciliation"
                )
        return cls(task_id, workflow, Path(target["ref"]).resolve(), kind)
