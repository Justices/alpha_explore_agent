"""Orchestration Task recovery from a verified domain recovery receipt."""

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
from alpha_research.orchestration.recovery.control_target import ControlRecoveryTarget


class RecoveryTaskMixin:
    def recover_task(
        self,
        orchestrator,
        task_id,
        *,
        gateway,
        batches=None,
        config=None,
        expected_workflow=None,
        saved_pilot=False,
    ):
        """Fail fast on duplicate task recovery before replaying any handler."""
        # Separate from the task's execution lock: reconcile() legitimately
        # acquires that lock after the recovery receipt has been written.
        lock_path = orchestrator._path(task_id).with_suffix(".recover.lock")
        try:
            with SingleWriterLock(lock_path):
                return self._recover_task_locked(
                    orchestrator,
                    task_id,
                    gateway=gateway,
                    batches=batches,
                    config=config,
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
        gateway,
        batches=None,
        config=None,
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
        if saved_pilot and gateway is not None:
            raise RecoveryError(
                "Local Regular Pilot requires offline saved-review recovery"
            )
        step = binding.step
        target = task.get("recovery_target") or {}
        request = task["request"]

        result = self.recover(
            target["ref"],
            gateway=gateway,
            batches=batches,
            config=config,
            expected_workflow=task["workflow"],
            task_id=task_id,
            step=step,
        )
        if task["workflow"] == "regular":
            from alpha_research.application.regular_composition import (
                build_campaign_execution,
            )

            result = build_campaign_execution(batches, gateway).execute(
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

        journal = self.journal_for(target["ref"])
        if (
            not isinstance(journal, dict)
            or journal.get("status") != "COMPLETED"
            or journal.get("task_id") != task_id
            or journal.get("step") != step
        ):
            raise RecoveryError("domain recovery journal is not verified for this task")
        receipt_root = self.journal_root / "tasks"
        receipt_path = receipt_root / f"{task_id}.json"
        receipt_root.mkdir(parents=True, exist_ok=True)
        journal_path = self._journal_path(
            task["workflow"], Path(target["ref"]).resolve()
        )
        # A recovered Simulation is not the same as a completed research run.
        # If the P9 budget still has rounds (or Regular still has Campaign work),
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
