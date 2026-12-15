"""Workflow-specific recovery execution and iteration reconciliation."""

from pathlib import Path

from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.state.fingerprint import fingerprint_json as _canonical_sha256
from alpha_research.orchestration.recovery.contracts import (
    RecoveryError,
    _now,
)


from alpha_research.orchestration.recovery.inspection import RecoveryInspector
from alpha_research.orchestration.recovery.iteration import IterationRecovery


class RecoveryCoordinator:
    """Serialize one recovery attempt over a fixed graph of receipt handlers."""

    def __init__(self, state_root, *, batches=None, recover_native=None):
        self.state_root = Path(state_root).resolve()
        self.inspector = RecoveryInspector(self.state_root)
        self.journals = self.inspector.journals
        self.iterations = IterationRecovery(self.state_root)
        self.batches = batches
        self.recover_native = recover_native

    def recover(self, target, *, expected_workflow=None, task_id=None, step=None):
        """Serialize recovery by target across processes, including handler work.

        A second caller cannot pass the journal existence check while the
        first is creating its intent. The lock is independent of CLI agent.lock.
        """
        path = self.inspector.resolve_target(target)
        workflow, _, _, _ = self.inspector.inspect(path)
        journal_path = self.journals.path_for(workflow, path)
        try:
            with SingleWriterLock(journal_path.with_suffix(".lock")):
                # Re-inspect under the lock: the intent could have changed
                # since the initial safety preflight.
                return self._recover_locked(
                    path,
                    expected_workflow=expected_workflow,
                    task_id=task_id,
                    step=step,
                )
        except WriterLockError as exc:
            raise RecoveryError(
                "another recovery writer is already processing this target"
            ) from exc

    def _recover_locked(
        self, target, *, expected_workflow=None, task_id=None, step=None
    ):
        """Recover one existing intent without reposting unknown simulation.

        Regular targets are batch directories. Super and Optimization targets
        are their simulation_intent.json files. All targets must live below the
        configured state root.
        """
        path = self.inspector.resolve_target(target)
        workflow, resolved, intent, fingerprint = self.inspector.inspect(path)
        if expected_workflow is not None and expected_workflow != workflow:
            raise RecoveryError(
                f"recovery target is {workflow}, not requested {expected_workflow}"
            )
        if workflow == "regular" and self.batches is None:
            raise RecoveryError("Regular recovery requires the existing ResearchAgent")
        if workflow in {"super", "optimization"} and self.recover_native is None:
            raise RecoveryError(
                "Super/Optimization recovery requires the composed receipt recovery service"
            )
        if (task_id is None) != (step is None):
            raise RecoveryError("task_id and step must be supplied together")
        if task_id is not None and step != "execute":
            raise RecoveryError("workflow recovery can reconcile only the execute step")
        journal_path = self.journals.path_for(workflow, resolved)
        if journal_path.exists():
            journal = self.journals.read(journal_path, "recovery journal")
            if (
                journal.get("target_fingerprint") != fingerprint
                or journal.get("task_id") != task_id
                or journal.get("step") != step
            ):
                raise RecoveryError(
                    "recovery target evidence changed or task binding changed; manual review required"
                )
            if journal.get("status") == "COMPLETED":
                result = journal.get("result")
                if not isinstance(result, dict) or journal.get(
                    "result_sha256"
                ) != _canonical_sha256(result):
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
        self.journals.save(journal_path, journal)

        try:
            if workflow == "regular":
                result = self.batches.resume(resolved)
            else:
                recover_fn = self.recover_native
                if recover_fn is None:
                    raise RecoveryError(
                        "workflow receipt recovery service was not composed"
                    )
                result = recover_fn(resolved)
            if not isinstance(result, dict):
                raise RecoveryError("workflow recovery returned a non-object result")
            if workflow in {"super", "optimization"}:
                result = self.iterations.reconcile(
                    workflow, resolved, result, journal_path
                )
            result_digest = _canonical_sha256(result)
            journal.update(
                status="COMPLETED",
                result=result,
                result_sha256=result_digest,
                completed_at=_now(),
                updated_at=_now(),
            )
            self.journals.save(journal_path, journal)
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
            self.journals.save(journal_path, journal)
            if isinstance(exc, RecoveryError):
                raise
            raise RecoveryError(
                f"{workflow} recovery failed and is blocked for manual review: "
                f"{type(exc).__name__}"
            ) from exc
