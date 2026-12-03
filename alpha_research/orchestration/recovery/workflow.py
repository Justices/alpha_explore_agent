"""Workflow-specific recovery execution and iteration reconciliation."""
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
    RecoveryError, _now, _sha256_bytes,
)


class RecoveryExecutionMixin:
    def recover(self, target, *, gateway, batches=None, config=None, expected_workflow=None,
                task_id=None, step=None):
        """Serialize recovery by target across processes, including handler work.

        A second caller cannot pass the journal existence check while the
        first is creating its intent. The lock is independent of CLI agent.lock.
        """
        path = self._resolve_target(target)
        workflow, _, _, _ = self._inspect(path)
        journal_path = self._journal_path(workflow, path)
        try:
            with SingleWriterLock(journal_path.with_suffix(".lock")):
                # Re-inspect under the lock: the intent could have changed
                # since the initial safety preflight.
                return self._recover_locked(
                    path, gateway=gateway, batches=batches, config=config,
                    expected_workflow=expected_workflow,
                    task_id=task_id, step=step)
        except WriterLockError as exc:
            raise RecoveryError(
                "another recovery writer is already processing this target") from exc

    def _iteration_research_id(self, workflow, target):
        """Resolve the iteration session from its immutable domain record."""
        from alpha_research.state.records import ResearchRecordStore

        store = ResearchRecordStore(self.state_root)
        if workflow == "regular":
            context_path = Path(target) / "batch_context.json"
            context = read_json(context_path)
            return context.get("research_id") if isinstance(context, dict) else None
        intent = self._read_json(target, "simulation intent")
        run_id = intent.get("run_id")
        if workflow == "super" and isinstance(run_id, str):
            try:
                return store.get("super_run", run_id).get("research_id")
            except (FileNotFoundError, ValueError):
                return None
        if workflow == "optimization":
            matches = [row for row in store.list("candidate_branch")
                       if row.get("simulation_intent_ref") == str(Path(target).resolve())]
            return matches[0].get("research_id") if len(matches) == 1 else None
        return None

    def _reconcile_iteration(self, workflow, target, result, recovery_ref):
        """Close the interrupted P9 round only from a verified recovery receipt."""
        research_id = self._iteration_research_id(workflow, target)
        if not isinstance(research_id, str):
            return result
        prefix = {
            "regular": "regular:campaign:",
            "super": "super:",
            "optimization": "optimization:",
        }.get(workflow)
        if not prefix or not research_id.startswith(prefix):
            return result
        session_id = research_id[len(prefix):]
        if len(session_id) != 32 or any(
                char not in "0123456789abcdef" for char in session_id):
            return result
        from alpha_research.workflows.iteration import IterationLedger

        ledger_path = (self.state_root / "state" / "research_v1_1" /
                       "iterations" / f"{session_id}.json")
        saved = read_json(ledger_path)
        if not isinstance(saved, dict):
            return result
        request = saved.get("request")
        if not isinstance(request, dict):
            raise RecoveryError("iteration ledger request is unreadable during recovery")
        ledger = IterationLedger(
            self.state_root, session_id=session_id, workflow=workflow,
            objective=request.get("objective"), scope=request.get("scope"),
            source_ref=request.get("source_ref"),
            max_iterations=request.get("max_iterations"))
        reconciled = ledger.record
        if any(row.get("status") == "RECOVERY_REQUIRED"
               for row in ledger.record.get("rounds", [])):
            reconciled = ledger.reconcile_recovery(
                recovery_ref=str(recovery_ref), result=result)
        output = dict(result)
        output["iteration_session_id"] = session_id
        output["iteration_ref"] = str(ledger.path)
        output["iteration_status"] = reconciled.get("status")
        output["iteration_budget"] = reconciled["budget"]
        output["iteration_stop_reason"] = reconciled["stop_reason"]
        output["iterations_completed"] = len(reconciled["rounds"])
        return output

    def _recover_locked(self, target, *, gateway, batches=None, config=None,
                        expected_workflow=None, task_id=None, step=None):
        """Recover one existing intent without reposting unknown simulation.

        Regular targets are batch directories. Super and Optimization targets
        are their simulation_intent.json files. All targets must live below the
        configured state root.
        """
        path = self._resolve_target(target)
        workflow, resolved, intent, fingerprint = self._inspect(path)
        if expected_workflow is not None and expected_workflow != workflow:
            raise RecoveryError(
                f"recovery target is {workflow}, not requested {expected_workflow}"
            )
        if workflow == "regular" and batches is None:
            raise RecoveryError("Regular recovery requires the existing ResearchAgent")
        if workflow in {"super", "optimization"} and gateway is None:
            raise RecoveryError("Super/Optimization recovery requires the platform gateway")
        if (task_id is None) != (step is None):
            raise RecoveryError("task_id and step must be supplied together")
        if task_id is not None and step != "execute":
            raise RecoveryError("workflow recovery can reconcile only the execute step")
        journal_path = self._journal_path(workflow, resolved)
        if journal_path.exists():
            journal = self._read_json(journal_path, "recovery journal")
            if (journal.get("target_fingerprint") != fingerprint
                    or journal.get("task_id") != task_id
                    or journal.get("step") != step):
                raise RecoveryError(
                    "recovery target evidence changed or task binding changed; manual review required"
                )
            if journal.get("status") == "COMPLETED":
                result = journal.get("result")
                if (not isinstance(result, dict)
                        or journal.get("result_sha256") != _canonical_sha256(result)):
                    raise RecoveryError("completed recovery journal result is corrupt")
                return result
            raise RecoveryError(
                "recovery is already RUNNING or BLOCKED; automatic replay is prohibited"
            )

        now = _now()
        journal = {
            "schema_version": 1,
            "recovery_id": journal_path.stem,
            "workflow": workflow,
            "target_ref": str(resolved),
            "target_fingerprint": fingerprint,
            "task_id": task_id,
            "step": step,
            "status": "RUNNING",
            "started_at": now,
            "updated_at": now,
            "result": None,
            "result_sha256": None,
            "failure": None,
        }
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(journal_path, journal)

        try:
            if workflow == "regular":
                result = batches.resume(resolved)
            else:
                recover_fn = self._simulation_recover
                if recover_fn is None:
                    raise RecoveryError("workflow receipt recovery service was not composed")
                result = recover_fn(resolved)
            if not isinstance(result, dict):
                raise RecoveryError("workflow recovery returned a non-object result")
            if workflow in {"super", "optimization"}:
                result = self._reconcile_iteration(
                    workflow, resolved, result, journal_path)
            result_digest = _canonical_sha256(result)
            journal.update(
                status="COMPLETED",
                result=result,
                result_sha256=result_digest,
                completed_at=_now(),
                updated_at=_now(),
            )
            atomic_write_json(journal_path, journal)
            return result
        except Exception as exc:
            journal.update(
                status="BLOCKED",
                failure={
                    "type": type(exc).__name__,
                    # External exception messages can contain request data or
                    # credentials. Persist the class only, never provider text.
                    "reason": "recovery_handler_failed_manual_review_required",
                },
                updated_at=_now(),
            )
            atomic_write_json(journal_path, journal)
            if isinstance(exc, RecoveryError):
                raise
            raise RecoveryError(
                f"{workflow} recovery failed and is blocked for manual review: "
                f"{type(exc).__name__}"
            ) from exc

