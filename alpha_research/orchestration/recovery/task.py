"""Orchestration Task recovery from a verified domain recovery receipt."""
from pathlib import Path

from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.state.fingerprint import fingerprint_json as _canonical_sha256
from alpha_research.orchestration.recovery.contracts import (
    RecoveryError,
    _now,
    _sha256_bytes,
)
from alpha_research.orchestration.recovery.control_target import ControlRecoveryTarget


class TaskRecoveryService:
    def __init__(self, recovery, *, campaigns=None):
        self.recovery = recovery
        self.campaigns = campaigns
        self.state_root = recovery.state_root
        self.journals = recovery.journals

    def recover_task(
        self,
        orchestrator,
        task_id,
        *,
        expected_workflow=None,
        saved_pilot=False,
    ):
        """Fail fast on duplicate task recovery before replaying any handler."""
        # Separate from the task's execution lock: reconcile() legitimately
        # acquires that lock after the recovery receipt has been written.
        lock_path = orchestrator.tasks.path_for(task_id).with_suffix(".recover.lock")
        try:
            with SingleWriterLock(lock_path):
                return self._recover_task_locked(
                    orchestrator,
                    task_id,
                    expected_workflow=expected_workflow,
                    saved_pilot=saved_pilot,
                )
        except WriterLockError as exc:
            raise RecoveryError(
                "another recovery writer is already processing this task"
            ) from exc

    def _recover_task_locked(
        self,
        orchestrator,
        task_id,
        *,
        expected_workflow=None,
        saved_pilot=False,
    ):
        """Recover a blocked orchestration execute step from its bound domain artifact."""
        task = orchestrator.load(task_id)
        binding = ControlRecoveryTarget.load(
            orchestrator,
            task_id,
            self.state_root,
            expected_workflow=expected_workflow,
            saved_pilot=saved_pilot,
        )
        if saved_pilot and (
            self.campaigns is None or self.campaigns.gateway is not None):
            raise RecoveryError(
                "Local Regular Pilot requires offline saved-review recovery"
            )
        step = binding.step
        target = task.get("recovery_target") or {}
        request = task["request"]

        result = self.recovery.recover(
            target["ref"],
            expected_workflow=task["workflow"],
            task_id=task_id,
            step=step,
        )
        if task["workflow"] == "regular":
            if self.campaigns is None:
                raise RecoveryError (
                "Regular task recovery requires its composed Campaign service"
            )

            result = self.campaigns.execute(
                objective=request["objective"],
                region=request["region"],
                dataset_ids=request.get("dataset_ids"),
                category=request.get("category"),
                delay=request.get("delay"),
                universe=request.get("universe"),
                max_batches=request.get("max_batches", 1),
                ppa_profile=bool(request.get("ppa_profile", request.get("ppa", False))),
                recovery_batch=target["ref"],
                saved_pilot=saved_pilot,
            )

        journal = self.recovery.inspector.journal_for(target["ref"])
        if (
            not isinstance(journal, dict)
            or journal.get("status") != "COMPLETED"
            or journal.get("task_id") != task_id
            or journal.get("step") != step
        ):
            raise RecoveryError("domain recovery journal is not verified for this task")
        receipt_root = self.journals.root / "tasks"
        receipt_path = receipt_root / f"{task_id}.json"
        receipt_root.mkdir(parents=True, exist_ok=True)
        journal_path = self.journals.path_for(
            task["workflow"], Path(target["ref"]).resolve()
        )
        # A recovered Simulation is not the same as a completed research run.
        # If the iteration budget still has rounds (or Regular still has Campaign work),
        # keep the orchestration Task BLOCKED and hand the verified checkpoint
        # back to the operator. Never silently mark a partial Campaign complete.
        iteration_complete = False
        iteration_ref = result.get("iteration_ref")
        if isinstance(iteration_ref, str):
            iteration_path = Path(iteration_ref).expanduser()
            iteration_root = (
                self.state_root / "state" / "research_v1_1" / "iterations"
            ).resolve()
            if (
                not iteration_path.is_symlink()
                and not iteration_path.parent.is_symlink()
            ):
                iteration_path = iteration_path.resolve()
                if (
                    iteration_path.is_relative_to(iteration_root)
                    and iteration_path.is_file()
                ):
                    iteration_record = read_json(iteration_path)
                    iteration_complete = (
                        isinstance(iteration_record, dict)
                        and iteration_record.get("status") == "COMPLETED"
                        and iteration_record.get("budget", {}).get("reserved") == 0
                    )
        if iteration_complete is not True:
            receipt = {
                "schema_version": 1,
                "status": "RECOVERED_AWAITING_EXPLICIT_CONTINUATION",
                "task_id": task_id,
                "workflow": task["workflow"],
                "step": step,
                "target_kind": target["kind"],
                "target_ref": target["ref"],
                "recovery_id": journal["recovery_id"],
                "recovery_journal_ref": str(journal_path),
                "recovery_journal_sha256": _sha256_bytes(journal_path.read_bytes()),
                "outcome": result,
                "outcome_sha256": _canonical_sha256(result),
                "automatic_resume_allowed": False,
                "simulation_invoked": False,
                "alpha_submission_invoked": False,
                "created_at": _now(),
            }
            atomic_write_json(receipt_path, receipt)
            return {
                "schema_version": 1,
                "status": "RECOVERED_AWAITING_EXPLICIT_CONTINUATION",
                "task_id": task_id,
                "workflow": task["workflow"],
                "recovery_receipt_ref": str(receipt_path),
                "iteration_ref": iteration_ref,
                "automatic_resume_allowed": False,
                "simulation_invoked": False,
                "alpha_submission_invoked": False,
                "task_remains_blocked": True,
            }

        receipt = {
            "schema_version": 1,
            "status": "COMPLETED",
            "task_id": task_id,
            "workflow": task["workflow"],
            "step": step,
            "target_kind": target["kind"],
            "target_ref": target["ref"],
            "recovery_id": journal["recovery_id"],
            "recovery_journal_ref": str(journal_path),
            "recovery_journal_sha256": _sha256_bytes(journal_path.read_bytes()),
            "outcome": result,
            "outcome_sha256": _canonical_sha256(result),
            "created_at": _now(),
        }
        atomic_write_json(receipt_path, receipt)
        receipt_sha256 = _sha256_bytes(receipt_path.read_bytes())
        return orchestrator.reconcile(
            task_id,
            step,
            result,
            receipt_ref=str(receipt_path),
            receipt_sha256=receipt_sha256,
        )
