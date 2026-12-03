"""An explicit recovery capability bound to one workspace and its services."""

from pathlib import Path
from hashlib import sha256

from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.json_contract import read_strict_object


class ResearchRecovery:
    def __init__(
        self,
        *,
        coordinator,
        gateway,
        batches,
        config,
        identity,
        locked_request,
        control=None,
    ):
        self.coordinator = coordinator
        self.gateway = gateway
        self.batches = batches
        self.config = config
        self.control = control
        self.identity = identity
        self.locked_request = locked_request

    def recover(self, request):
        if request.kind == "control":
            if self.control is None:
                raise ValueError("control recovery was not composed")
            control_result = self.coordinator.recover_task(
                self.control,
                request.control_task_id,
                gateway=self.gateway,
                batches=self.batches,
                config=self.config,
                expected_workflow=request.workflow,
            )
            return self._iteration_outcome(
                request, self._control_outcome(request, control_result)
            )
        result = self.coordinator.recover(
            request.target,
            gateway=self.gateway,
            batches=self.batches,
            config=self.config,
            expected_workflow=request.workflow,
        )
        return self._iteration_outcome(request, result)

    def _iteration_outcome(self, request, result):
        if request.workflow == "regular":
            return result
        research_id = self.identity.research_id
        session_id = research_id.removeprefix(request.workflow + ":")
        if len(session_id) != 32 or any(
            char not in "0123456789abcdef" for char in session_id
        ):
            raise ValueError("recovered research has no native iteration identity")
        root = self.coordinator.state_root / "state/research_v1_1/iterations"
        path = root / (session_id + ".json")
        if (
            any(item.is_symlink() for item in (path, *path.parents))
            or result.get("iteration_ref") not in {None, str(path)}
            or result.get("iteration_session_id") not in {None, session_id}
        ):
            raise ValueError("recovered iteration reference changed")
        if not path.exists():
            return {
                **result,
                "iteration_session_id": session_id,
                "iteration_ref": str(path),
                "iteration_evidence_missing": True,
            }
        row = read_strict_object(path, "recovered iteration")
        if (
            row.get("session_id") != path.stem
            or row.get("workflow") != request.workflow
            or row.get("request_sha256") != fingerprint_json(row.get("request"))
            or row.get("request", {}).get("objective") != self.locked_request.objective
            or row.get("request", {}).get("max_iterations")
            != self.locked_request.max_iterations
        ):
            raise ValueError("recovered iteration identity changed")
        budget = row["budget"]
        if (
            any(
                type(budget.get(key)) is not int
                for key in ("limit", "used", "reserved")
            )
            or not 0 <= budget["used"] <= budget["limit"]
            or not 0 <= budget["reserved"] <= budget["limit"] - budget["used"]
            or budget["limit"] != row["request"]["max_iterations"]
        ):
            raise ValueError("recovered iteration budget is invalid")
        return {
            **result,
            "iteration_session_id": session_id,
            "iteration_ref": str(path),
            "iteration_budget": budget,
            "iteration_status": row["status"],
            "iteration_stop_reason": row["stop_reason"],
            "iterations_completed": len(row["rounds"]),
        }

    def _control_outcome(self, request, control_result):
        path = (
            self.coordinator.journal_root
            / "tasks"
            / (request.control_task_id + ".json")
        )
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ValueError("control recovery receipt is symlinked")
        receipt = read_strict_object(path, "control recovery receipt")
        domain_result = receipt.get("outcome")
        if (
            receipt.get("task_id") != request.control_task_id
            or receipt.get("workflow") != request.workflow
            or receipt.get("step") != "execute"
            or receipt.get("target_ref") != str(Path(request.target).resolve())
            or not isinstance(domain_result, dict)
            or receipt.get("outcome_sha256") != fingerprint_json(domain_result)
        ):
            raise ValueError("control recovery receipt differs from its domain outcome")
        continuation = (
            receipt.get("status") == "RECOVERED_AWAITING_EXPLICIT_CONTINUATION"
        )
        if continuation:
            if (
                control_result.get("status") != receipt["status"]
                or control_result.get("recovery_receipt_ref") != str(path)
                or control_result.get("task_remains_blocked") is not True
            ):
                raise ValueError(
                    "control continuation checkpoint differs from its receipt"
                )
        elif (
            receipt.get("status") != "COMPLETED"
            or control_result.get("task_id") != request.control_task_id
            or control_result.get("checkpoints", {}).get("execute") != domain_result
            or control_result.get("reconciliation", {}).get("receipt_ref") != str(path)
            or control_result.get("reconciliation", {}).get("receipt_sha256")
            != sha256(path.read_bytes()).hexdigest()
        ):
            raise ValueError("control task did not confirm its recovered domain result")
        return {
            **domain_result,
            "control_task_id": request.control_task_id,
            "control_status": control_result["status"],
            "recovery_receipt_ref": str(path),
            "explicit_continuation_required": continuation,
        }
