"""Recovery target inspection, journal management and manual disposition."""

from pathlib import Path

from alpha_research.state.fingerprint import fingerprint_json as _canonical_sha256
from alpha_research.orchestration.recovery.contracts import (
    RecoveryError,
    _sha256_bytes,
)


from alpha_research.orchestration.recovery.repository import RecoveryJournalRepository


class RecoveryInspector:
    def __init__(self, state_root):
        self.state_root = Path(state_root).resolve()
        self.journals = RecoveryJournalRepository(self.state_root)

    RECOVERABLE = {"POSTING", "OUTCOME_UNKNOWN", "RESPONSE_RECEIVED", "READ_BACK"}

    def resolve_target(self, target):
        candidate = Path(target).expanduser()
        if any(
            part.is_symlink()
            for part in (candidate.absolute(), *candidate.absolute().parents)
        ):
            raise RecoveryError("recovery target cannot be a symlink")
        path = candidate.resolve()
        if not path.is_relative_to(self.state_root):
            raise RecoveryError("recovery target is outside the configured state root")
        if not path.exists():
            raise RecoveryError("recovery target does not exist")
        return path

    def inspect(self, path):
        if path.is_dir():
            intent_path = path / "simulation_intent.json"
            intent = self.journals.read(intent_path, "Regular simulation intent")
            status = intent.get("status")
            if status not in self.RECOVERABLE:
                raise RecoveryError(
                    "Regular recovery is allowed only after submission began "
                    "or after READ_BACK; PREPARED intents are never submitted by recovery"
                )
            prereg_path = path / "prereg.json"
            prereg_digest = (
                _sha256_bytes(prereg_path.read_bytes())
                if prereg_path.is_file()
                else None
            )
            immutable = {
                "workflow": "regular",
                "batch_dir": str(path),
                "request": intent.get("request"),
                "settings": intent.get("settings"),
                "runner": (intent.get("metadata") or {}).get("runner"),
                "prereg_sha256": (intent.get("metadata") or {}).get("prereg_sha256"),
                "prereg_file_sha256": prereg_digest,
            }
            return "regular", path, intent, _canonical_sha256(immutable)

        intent = self.journals.read(path, "simulation intent")
        workflow = intent.get("workflow")
        if workflow not in {"super", "optimization"}:
            raise RecoveryError(
                "file recovery target must be a Super or Optimization simulation intent"
            )
        if intent.get("status") not in self.RECOVERABLE:
            raise RecoveryError(
                "simulation intent is not recoverable; PREPARED intents cannot be submitted"
            )
        request = intent.get("request")
        settings = intent.get("settings")
        if not isinstance(request, dict) or not isinstance(settings, dict):
            raise RecoveryError("simulation intent request/settings are invalid")
        immutable = {
            "schema_version": intent.get("schema_version"),
            "workflow": workflow,
            "run_id": intent.get("run_id"),
            "batch_id": intent.get("batch_id"),
            "request_sha256": intent.get("request_sha256"),
            "request": request,
            "settings": settings,
            "metadata": intent.get("metadata") or {},
        }
        return workflow, path, intent, _canonical_sha256(immutable)

    def inspect_target(self, target, *, expected_workflow=None, control_target=None):
        """Inspect existing recovery evidence without dispatching or writing."""
        path = self.resolve_target(target)
        workflow, resolved, intent, fingerprint = self.inspect(path)
        if control_target is not None and (
            control_target.reference != resolved or control_target.workflow != workflow
        ):
            raise RecoveryError("control task recovery artifact changed")
        if expected_workflow is not None and expected_workflow != workflow:
            raise RecoveryError(
                f"recovery target is {workflow}, not requested {expected_workflow}"
            )
        journal_path = self.journals.path_for(workflow, resolved)
        status = "RECOVERABLE"
        if journal_path.exists():
            journal = self.journals.read(journal_path, "recovery journal")
            if (
                journal.get("target_fingerprint") != fingerprint
                or journal.get("task_id")
                != (control_target.task_id if control_target else None)
                or journal.get("step")
                != (control_target.step if control_target else None)
            ):
                raise RecoveryError("recovery evidence or task binding changed")
            if journal.get("status") == "COMPLETED":
                result = journal.get("result")
                if not isinstance(result, dict) or journal.get(
                    "result_sha256"
                ) != _canonical_sha256(result):
                    raise RecoveryError("completed recovery journal result is corrupt")
                status = "COMPLETED"
            else:
                status = "BLOCKED"
        return {
            "status": status,
            "workflow": workflow,
            "target_ref": str(resolved),
            "intent_status": intent["status"],
            "journal_ref": str(journal_path) if journal_path.exists() else None,
            "simulation_invoked": False,
        }

    def journal_for(self, target):
        """Return the durable journal for a target, if one has been created."""
        path = self.resolve_target(target)
        workflow, _, _, _ = self.inspect(path)
        journal_path = self.journals.path_for(workflow, path)
        if not journal_path.exists():
            return None
        return self.journals.read(journal_path, "recovery journal")
