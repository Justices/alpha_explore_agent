"""Verify control checkpoint completion against the original recovery journal."""

from pathlib import Path
import hashlib

from alpha_research.errors import ResearchControlError
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.fingerprint import fingerprint_json as _hash
from alpha_research.domain.time import advanced_time


class ControlRecoveryReceiptVerifier:
    def __init__(self, bindings):
        self.bindings = bindings

    @staticmethod
    def _safe_path(reference):
        path = Path(reference).expanduser().absolute()
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ResearchControlError("recovery evidence path is symlinked")
        return path.resolve()

    def verify(self, aggregate, step, outcome, *, receipt_ref, receipt_sha256):
        task_id = aggregate.task_id
        task = aggregate.record()
        if (
            task["status"] != "BLOCKED"
            or task.get("failure", {}).get("step") != step
            or task["steps"].get(step) != "RUNNING"
        ):
            raise ResearchControlError("only blocked running step can be reconciled")
        if not isinstance(outcome, dict):
            raise ResearchControlError("reconciled outcome must be a JSON object")
        if not receipt_ref or not receipt_sha256:
            raise ResearchControlError("a verified recovery receipt is required")
        receipt_path = self._safe_path(receipt_ref)
        receipt_root = (
            self.bindings.workspace_for(task_id)
            / "state"
            / "research_v1_1"
            / "recoveries"
            / "tasks"
        ).resolve()
        if not receipt_path.is_relative_to(receipt_root) or not receipt_path.is_file():
            raise ResearchControlError(
                "recovery receipt must be under the task recovery journal"
            )
        try:
            receipt = read_strict_object(
                receipt_path, "recovery receipt", error_type=ResearchControlError
            )
        except (OSError, ValueError) as exc:
            raise ResearchControlError("recovery receipt is unreadable") from exc
        actual_sha = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
        if actual_sha != receipt_sha256:
            raise ResearchControlError(
                "recovery receipt does not verify this task outcome"
            )
        target = task.get("recovery_target") or {}
        journal_ref = receipt.get("recovery_journal_ref")
        if not isinstance(journal_ref, str) or not journal_ref:
            raise ResearchControlError("domain recovery journal reference is invalid")
        journal_root = (
            self.bindings.workspace_for(task_id)
            / "state"
            / "research_v1_1"
            / "recoveries"
        ).resolve()
        journal_path = self._safe_path(journal_ref)
        if not journal_path.is_relative_to(journal_root) or not journal_path.is_file():
            raise ResearchControlError(
                "domain recovery journal must stay under the recovery root"
            )
        try:
            journal = read_strict_object(
                journal_path, "domain recovery journal", error_type=ResearchControlError
            )
            journal_sha = hashlib.sha256(journal_path.read_bytes()).hexdigest()
        except (OSError, ValueError) as exc:
            raise ResearchControlError("domain recovery journal is unreadable") from exc
        if (
            journal.get("status") != "COMPLETED"
            or journal.get("task_id") != task_id
            or journal.get("step") != step
            or journal.get("workflow") != task["workflow"]
            or journal.get("recovery_id") != receipt.get("recovery_id")
            or journal.get("target_ref")
            != (task.get("recovery_target") or {}).get("ref")
            or journal_sha != receipt.get("recovery_journal_sha256")
        ):
            raise ResearchControlError(
                "domain recovery journal does not verify this task"
            )
        if (
            receipt.get("status") != "COMPLETED"
            or receipt.get("task_id") != task_id
            or receipt.get("workflow") != task["workflow"]
            or receipt.get("step") != step
            or receipt.get("target_ref") != target.get("ref")
            or receipt.get("target_kind") != target.get("kind")
            or receipt.get("outcome_sha256") != _hash(outcome)
        ):
            raise ResearchControlError(
                "recovery receipt does not verify this task outcome"
            )
        return {
            "receipt_ref": str(receipt_path),
            "receipt_sha256": actual_sha,
            "reconciled_at": advanced_time(),
        }
