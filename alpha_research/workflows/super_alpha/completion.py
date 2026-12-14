"""Finish both fresh and recovered Super readbacks through one lifecycle."""

from pathlib import Path
from alpha_research.progress import write_pipeline_progress, intent_readback_delay

from alpha_research.qualification.pending_audit import record_pending_audit
from alpha_research.domain.events import emit_execution_event
from alpha_research.workflows.native_feedback import stage_native_feedback


class SuperCompletion:
    def __init__(self, *, runs, qualification):
        self.runs = runs
        self.qualification = qualification

    def complete(self, run, *, intent_path, response, receipt, execution_context=None):
        row = receipt.rows[0]
        execution = run.execution.read_back(
            alpha_id=row["alpha_id"],
            intent_ref=intent_path,
            response_ref=response.response_ref,
            readback_ref=receipt.receipt_ref,
            runner=response.result.get("runner"),
        )
        run = self.runs.save_super(run.with_execution(execution))
        stage_native_feedback(self.runs, intent_path)
        emit_execution_event(
            execution_context,
            "super.simulation_readback_completed",
            research_id=run.research_id,
            run_id=run.run_id,
            batch_id=execution.batch_id,
            alpha_id=execution.candidate_alpha_id,
            readback_ref=execution.readback_ref,
        )
        audit_path = self.runs.evidence_path(
            execution.audit_ref
            or Path(run.platform_record_ref).with_name(
                f"{run.run_id}_{execution.batch_id}_audit.json"
            )
        )
        if not audit_path.exists():
            self.runs.write_evidence(
                audit_path, record_pending_audit(row["details"], workflow="super")
            )
        run = self.runs.save_super(
            run.with_execution(execution.attach_audit(audit_path))
        )
        emit_execution_event(
            execution_context,
            "super.audit_persisted",
            research_id=run.research_id,
            run_id=run.run_id,
            alpha_id=execution.candidate_alpha_id,
            audit_ref=str(audit_path),
        )
        qualification = self.qualification.qualify_live(
            workflow="super",
            alpha_id=execution.candidate_alpha_id,
            candidate_ref=run.run_id,
            source_ref=str(audit_path),
            evidence_refs={
                "simulation_intent": str(intent_path),
                "readback": execution.readback_ref,
                "audit": str(audit_path),
                "prereg": execution.prereg_ref or "",
            },
            fallback_details=row["details"],
        )
        run = self.runs.save_super(run.record_evaluation(qualification))
        stage_native_feedback(self.runs, intent_path, phase="qualified")
        stage_native_feedback(self.runs, intent_path, phase="analysis")
        emit_execution_event(
            execution_context,
            "super.qualification_completed",
            research_id=run.research_id,
            run_id=run.run_id,
            **qualification.to_record(),
        )
        write_pipeline_progress("原生流程资格结果已落盘", phase="batch_qualified",
                                workflow="super", metrics={"expressions": 1,
                                    "readback_delay_ms": intent_readback_delay(intent_path)})
        return self.result(run)

    @staticmethod
    def result(run):
        execution = run.execution
        return {
            "workflow": "super",
            "run_id": run.run_id,
            "research_id": run.research_id,
            "alpha_id": execution.candidate_alpha_id,
            "candidate_alpha_id": execution.candidate_alpha_id,
            "candidate_id": execution.candidate_id,
            "candidate_status": execution.candidate_status,
            "preferred_status": execution.preferred_status,
            "policy_sha256": execution.policy_sha256,
            "candidate_ref": execution.candidate_record_ref,
            "preferred_ref": execution.preferred_record_ref,
            "batch_id": execution.batch_id,
            "prereg_ref": execution.prereg_ref,
            "simulation_intent_ref": execution.simulation_intent_ref,
            "response_ref": execution.response_ref,
            "receipt_ref": execution.readback_ref,
            "readback_ref": execution.readback_ref,
            "audit_ref": execution.audit_ref,
            "proposal_sha256": run.proposal_sha256,
            "candidate_definition_sha256": run.candidate_definition_sha256,
            "simulation_invoked": execution.simulation_invoked,
            "alpha_submission_invoked": False,
            "status": execution.status,
            "record_ref": run.platform_record_ref,
            "budget": execution.budget,
            "unresolved": list(execution.unresolved),
        }
