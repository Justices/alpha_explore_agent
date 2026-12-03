"""Recovery target inspection, journal management and manual disposition."""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.state.fingerprint import fingerprint_json as _canonical_sha256
from alpha_research.orchestration.recovery.contracts import (
    RecoveryError,
    _now,
    _sha256_bytes,
)


class RecoveryInspectionMixin:
    def _resolve_target(self, target):
        candidate = Path(target).expanduser()
        if candidate.is_symlink() or candidate.parent.is_symlink():
            raise RecoveryError("recovery target cannot be a symlink")
        path = candidate.resolve()
        if not path.is_relative_to(self.state_root):
            raise RecoveryError("recovery target is outside the configured state root")
        if not path.exists():
            raise RecoveryError("recovery target does not exist")
        return path

    @staticmethod
    def _read_json(path, label):
        return read_strict_object(path, label, error_type=RecoveryError)

    def _inspect(self, path):
        if path.is_dir():
            intent_path = path / "simulation_intent.json"
            intent = self._read_json(intent_path, "Regular simulation intent")
            status = intent.get("status")
            if status not in self.REGULAR_SUBMITTING:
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

        intent = self._read_json(path, "simulation intent")
        workflow = intent.get("workflow")
        if workflow not in {"super", "optimization"}:
            raise RecoveryError(
                "file recovery target must be a Super or Optimization simulation intent"
            )
        if intent.get("status") not in self.SIMULATION_RECOVERABLE:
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

    def _journal_path(self, workflow, target):
        identity = _canonical_sha256(
            {
                "workflow": workflow,
                "target": str(target),
            }
        )
        return self.journal_root / f"{identity}.json"

    def inspect_target(self, target, *, expected_workflow=None, control_target=None):
        """Inspect existing recovery evidence without dispatching or writing."""
        path = self._resolve_target(target)
        workflow, resolved, intent, fingerprint = self._inspect(path)
        if control_target is not None and (
            control_target.reference != resolved or control_target.workflow != workflow
        ):
            raise RecoveryError("control task recovery artifact changed")
        if expected_workflow is not None and expected_workflow != workflow:
            raise RecoveryError(
                f"recovery target is {workflow}, not requested {expected_workflow}"
            )
        journal_path = self._journal_path(workflow, resolved)
        status = "RECOVERABLE"
        if journal_path.exists():
            journal = self._read_json(journal_path, "recovery journal")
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
        path = self._resolve_target(target)
        workflow, _, _, _ = self._inspect(path)
        journal_path = self._journal_path(workflow, path)
        if not journal_path.exists():
            return None
        return self._read_json(journal_path, "recovery journal")

    def record_manual_takeover(
        self, target, *, operator, decision, reason, evidence_refs=None, task_id=None
    ):
        """Append a human disposition to a BLOCKED journal without unblocking it.

        This is an audit handoff only: it never edits Task/Intent state, calls a
        workflow handler, or permits automatic replay.
        """
        path = self._resolve_target(target)
        workflow, resolved, _, _ = self._inspect(path)
        journal_path = self._journal_path(workflow, resolved)
        if not journal_path.is_file() or journal_path.is_symlink():
            raise RecoveryError("manual takeover requires an existing recovery journal")
        if not isinstance(operator, str) or not operator.strip() or len(operator) > 128:
            raise RecoveryError("manual takeover operator is required")
        if decision not in {"TAKE_OVER", "ABANDON", "ESCALATE"}:
            raise RecoveryError("unsupported manual takeover decision")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
            raise RecoveryError("manual takeover reason is required")
        refs = evidence_refs or []
        if (
            not isinstance(refs, list)
            or len(refs) > 20
            or any(not isinstance(value, (str, Path)) for value in refs)
        ):
            raise RecoveryError(
                "manual takeover evidence refs must be a list of at most 20 paths"
            )
        evidence = []
        for value in refs:
            evidence_path = Path(value).expanduser()
            if not evidence_path.is_absolute():
                evidence_path = Path.cwd() / evidence_path
            evidence_path = Path(os.path.abspath(evidence_path))
            resolved_evidence = evidence_path.resolve()
            cursor = evidence_path
            while cursor != cursor.parent:
                if cursor.is_symlink():
                    raise RecoveryError(
                        "manual takeover evidence cannot traverse symlinks"
                    )
                if cursor == self.state_root:
                    break
                cursor = cursor.parent
            if (
                not resolved_evidence.is_relative_to(self.state_root)
                or not resolved_evidence.is_file()
            ):
                raise RecoveryError(
                    "manual takeover evidence must be an existing file inside state root"
                )
            evidence.append(
                {
                    "ref": str(resolved_evidence),
                    "sha256": _sha256_bytes(resolved_evidence.read_bytes()),
                }
            )
        if decision == "TAKE_OVER" and not evidence:
            raise RecoveryError(
                "TAKE_OVER requires at least one verifiable evidence file"
            )

        manual_root = self.journal_root / "manual"
        if manual_root.is_symlink() or manual_root.parent.is_symlink():
            raise RecoveryError("manual takeover journal directory cannot be a symlink")
        manual_root.mkdir(parents=True, exist_ok=True)
        if not manual_root.resolve().is_relative_to(self.state_root):
            raise RecoveryError("manual takeover journal must stay inside state root")
        manual_path = manual_root / f"{journal_path.stem}.json"
        lock_path = manual_path.with_suffix(".lock")
        if manual_path.is_symlink() or lock_path.is_symlink():
            raise RecoveryError("manual takeover journal or lock cannot be a symlink")
        try:
            with SingleWriterLock(lock_path):
                journal = self._read_json(journal_path, "recovery journal")
                if journal.get("status") != "BLOCKED":
                    raise RecoveryError(
                        "manual takeover is available only for BLOCKED recovery"
                    )
                if task_id is not None and journal.get("task_id") != task_id:
                    raise RecoveryError(
                        "manual takeover Task binding does not match recovery journal"
                    )
                if manual_path.exists():
                    record = self._read_json(manual_path, "manual takeover journal")
                else:
                    record = {
                        "schema_version": 1,
                        "recovery_id": journal["recovery_id"],
                        "workflow": workflow,
                        "target_ref": str(resolved),
                        "recovery_journal_ref": str(journal_path),
                        "recovery_journal_sha256": _sha256_bytes(
                            journal_path.read_bytes()
                        ),
                        "task_id": journal.get("task_id"),
                        "decisions": [],
                        "created_at": _now(),
                    }
                if (
                    record.get("schema_version") != 1
                    or record.get("recovery_id") != journal.get("recovery_id")
                    or record.get("workflow") != workflow
                    or record.get("target_ref") != str(resolved)
                    or record.get("recovery_journal_ref") != str(journal_path)
                    or record.get("recovery_journal_sha256")
                    != _sha256_bytes(journal_path.read_bytes())
                    or record.get("task_id") != journal.get("task_id")
                    or not isinstance(record.get("decisions"), list)
                    or len(record["decisions"]) >= 1000
                ):
                    raise RecoveryError(
                        "manual takeover lineage changed or journal limit reached"
                    )
                entry = {
                    "decision_id": _canonical_sha256(
                        {
                            "recovery_id": journal["recovery_id"],
                            "operator": operator.strip(),
                            "decision": decision,
                            "reason": reason.strip(),
                            "evidence": evidence,
                            "sequence": len(record["decisions"]) + 1,
                        }
                    )[:32],
                    "operator": operator.strip(),
                    "decision": decision,
                    "reason": reason.strip(),
                    "evidence": evidence,
                    "created_at": _now(),
                    "execution_unblocked": False,
                    "automatic_replay_allowed": False,
                    "simulation_invoked": False,
                    "alpha_submission_invoked": False,
                }
                if any(
                    row.get("decision_id") == entry["decision_id"]
                    for row in record["decisions"]
                ):
                    raise RecoveryError("duplicate manual takeover decision")
                record["decisions"].append(entry)
                record["updated_at"] = _now()
                atomic_write_json(manual_path, record)
        except WriterLockError as exc:
            raise RecoveryError(
                "another operator is recording manual takeover"
            ) from exc
        return {
            "schema_version": 1,
            "status": "MANUAL_TAKEOVER_RECORDED",
            "recovery_id": journal["recovery_id"],
            "workflow": workflow,
            "task_id": journal.get("task_id"),
            "decision": decision,
            "manual_takeover_ref": str(manual_path),
            "execution_unblocked": False,
            "automatic_replay_allowed": False,
            "simulation_invoked": False,
            "alpha_submission_invoked": False,
        }
