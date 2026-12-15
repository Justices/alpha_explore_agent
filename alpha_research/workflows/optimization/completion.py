"""Complete an independent Optimization branch after verified readback."""

from pathlib import Path
from alpha_research.progress import write_pipeline_progress, intent_readback_delay
import json

from alpha_research.domain.time import advanced_time
from alpha_research.qualification.pending_audit import record_pending_audit
from alpha_research.simulation.ports import CaseBinding, PlatformCasePort
from alpha_research.workflows.optimization.contracts import (
    OptimizationError,
    _source_properties_digest,
)
from alpha_research.domain.events import emit_execution_event
from alpha_research.workflows.native_feedback import stage_native_feedback


class OptimizationCompletion:
    def __init__(self, *, runs, gateway, qualification):
        self.runs = runs
        self.gateway = gateway
        self.qualification = qualification

    def complete(
        self, branch, *, intent_path, response, receipt, execution_context=None
    ):
        row = receipt.rows[0]
        source = branch.source
        snapshot = self.runs.source_details(source)
        branch = self.runs.save_branch_outcome(
            branch.with_execution(
                branch.execution.read_back(
                    alpha_id=row["alpha_id"],
                    intent_ref=intent_path,
                    response_ref=response.response_ref,
                    readback_ref=receipt.receipt_ref,
                    runner=response.result.get("runner"),
                )
            )
        )
        emit_execution_event(
            execution_context,
            "optimization.simulation_readback_completed",
            research_id=branch.research_id,
            run_id=branch.run_id,
            batch_id=branch.execution.batch_id,
            candidate_alpha_id=row["alpha_id"],
            readback_ref=str(receipt.receipt_ref),
        )
        gateway = PlatformCasePort(
            self.gateway, CaseBinding(branch.run_id, branch.run_id)
        )
        latest = gateway.call("get_alpha_details", alpha_id=source.alpha_id)
        if (
            not isinstance(latest, dict)
            or _source_properties_digest(latest) != source.properties_sha256
        ):
            self.runs.save_branch_outcome(branch.source_unresolved())
            raise OptimizationError(
                "source Alpha definition could not be verified unchanged after simulation"
            )
        branch = self.runs.save_branch_outcome(
            branch.verify_source(properties_sha256=_source_properties_digest(latest))
        )
        stage_native_feedback(self.runs, intent_path)
        emit_execution_event(
            execution_context,
            "optimization.source_integrity_verified",
            research_id=branch.research_id,
            run_id=branch.run_id,
            source_alpha_id=source.alpha_id,
            source_properties_sha256=source.properties_sha256,
        )
        audit_path = self.runs.evidence_path(
            branch.execution.audit_ref
            or Path(intent_path).with_name(f"{branch.run_id}_audit.json")
        )
        if not audit_path.exists():
            audit = record_pending_audit(
                row["details"], workflow="optimization", source=snapshot
            )
            audit.update(
                source_properties_sha256=source.properties_sha256,
                source_snapshot_sha256=source.snapshot_sha256,
            )
            self.runs.write_evidence(audit_path, audit)
        audit = self.runs.read_evidence(audit_path)
        branch = self.runs.save_branch_outcome(
            branch.with_execution(branch.execution.attach_audit(audit_path))
        )
        report_path = self.runs.evidence_path(
            branch.report_ref
            or Path(intent_path).with_name(f"{branch.run_id}_optimization_report.json")
        )
        self.runs.write_evidence(report_path, self._report(branch, audit))
        branch = self.runs.save_branch_outcome(branch.attach_report(report_path))
        qualification = self.qualification.qualify_live(
            workflow="optimization",
            alpha_id=row["alpha_id"],
            candidate_ref=branch.branch_id,
            source_ref=str(report_path),
            evidence_refs={
                "source_snapshot": source.snapshot_ref,
                "simulation_intent": str(intent_path),
                "readback": str(receipt.receipt_ref),
                "audit": str(audit_path),
                "optimization_report": str(report_path),
            },
            fallback_details=row["details"],
        )
        branch = self.runs.save_branch_outcome(
            branch.record_evaluation(qualification, qualification.policy_sha256)
        )
        self.runs.write_evidence(report_path, self._report(branch, audit))
        stage_native_feedback(self.runs, intent_path, phase="qualified")
        stage_native_feedback(self.runs, intent_path, phase="analysis")
        if branch.source.source_type == "regular":
            stage_native_feedback(self.runs, intent_path, phase="data")
        emit_execution_event(
            execution_context,
            "optimization.qualification_completed",
            research_id=branch.research_id,
            run_id=branch.run_id,
            source_alpha_id=source.alpha_id,
            candidate_alpha_id=row["alpha_id"],
            **qualification.to_record(),
        )
        write_pipeline_progress("原生流程资格结果已落盘", phase="batch_qualified",
                                workflow="optimization", metrics={"expressions": 1,
                                    "readback_delay_ms": intent_readback_delay(intent_path)})
        return self.result(branch)

    def _report(self, branch, audit):
        source, execution = branch.source, branch.execution
        previous = (
            self.runs.read_evidence(branch.report_ref) if branch.report_ref else {}
        )
        return {
            "schema_version": 1,
            "workflow": "optimization",
            "run_id": branch.run_id,
            "source_alpha_id": source.alpha_id,
            "source_type": source.source_type,
            "source_ref": self.runs.source_ref(source),
            "source_snapshot_ref": source.snapshot_ref,
            "source_snapshot_sha256": source.snapshot_sha256,
            "source_properties_sha256": source.properties_sha256,
            "candidate_branch_id": branch.branch_id,
            "research_id": branch.research_id,
            "proposal_sha256": branch.proposal_sha256,
            "candidate_definition_sha256": branch.candidate_definition_sha256,
            "candidate_alpha_id": execution.candidate_alpha_id,
            "objective": branch.objective,
            "hypothesis": branch.hypothesis,
            "rationale": branch.rationale,
            "changes": json.loads(branch.changes_json),
            "effective_settings": branch.settings,
            "dataset_id": branch.dataset_id,
            "simulation_intent_ref": execution.simulation_intent_ref,
            "readback_ref": execution.readback_ref,
            "audit_ref": execution.audit_ref,
            "source_unchanged_verified": branch.source_unchanged_verified,
            "candidate_id": execution.candidate_id,
            "candidate_status": execution.candidate_status or execution.status,
            "preferred_status": execution.preferred_status,
            "policy_sha256": execution.policy_sha256,
            "candidate_record_ref": execution.candidate_record_ref,
            "preferred_record_ref": execution.preferred_record_ref,
            "pending": list(execution.unresolved)
            if execution.candidate_id
            else audit["pending"],
            "created_at": previous.get("created_at") or advanced_time(),
            "updated_at": advanced_time(),
        }

    def result(self, branch):
        execution = branch.execution
        return {
            "workflow": "optimization",
            "run_id": branch.run_id,
            "research_id": branch.research_id,
            "branch_id": branch.branch_id,
            "branch_ref": self.runs.branch_ref(branch),
            "source_alpha_id": branch.source.alpha_id,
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
            "report_ref": branch.report_ref,
            "source_unchanged_verified": branch.source_unchanged_verified,
            "simulation_invoked": execution.simulation_invoked,
            "alpha_submission_invoked": False,
            "proposal_sha256": branch.proposal_sha256,
            "candidate_definition_sha256": branch.candidate_definition_sha256,
            "status": execution.status,
            "budget": execution.budget,
            "unresolved": list(execution.unresolved),
        }
