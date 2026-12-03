"""Optimization research workflow and candidate qualification."""

from alpha_research.simulation.ports import CaseBinding, PlatformCasePort

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from alpha_research.state.store import atomic_write_json
from alpha_research.qualification.pending_audit import record_pending_audit
from alpha_research.simulation.receipts import SimulationReadbackError
from alpha_research.workflows.optimization.contracts import (
    _emit,
    OptimizationError,
    _now,
    _source_properties_digest,
    _put_advanced,
)


class OptimizationRunRunner:
    def __init__(
        self,
        *,
        simulation,
        gateway,
        records,
        planner,
        qualification,
        stop_flag,
        sources,
        branches,
        state_root,
    ):
        self.simulation = simulation
        self.gateway = gateway
        self.records = records
        self.planner = planner
        self.qualification = qualification
        self.stop_flag = stop_flag
        self.sources = sources
        self.branches = branches
        self.state_root = Path(state_root).resolve()

    def execute(
        self,
        *,
        alpha_id: str,
        objective: str,
        region: str | None = None,
        execution_context=None,
        run_id=None,
        research_id=None,
        expected_dataset=None,
        expected_settings=None,
        ppa_profile=False,
        selection_evidence=None,
        preparation_handoff=None,
    ):
        """Prepare and execute one independent candidate within the locked source scope."""
        gateway, state_root = self.gateway, self.state_root
        stop_flag = self.stop_flag
        if not isinstance(objective, str) or not objective.strip():
            raise OptimizationError("optimization objective is required")
        run_id = run_id or uuid4().hex
        active_research_id = research_id or f"optimization:{run_id}"
        if execution_context is not None:
            bind_identity = execution_context.get("bind_research_identity")
            if callable(bind_identity):
                bind_identity(active_research_id)
        _emit(
            execution_context,
            "optimization.research_started",
            run_id=run_id,
            source_alpha_id=alpha_id,
            region=region,
        )
        root = Path(state_root).resolve()
        work_dir = root / "state" / "research_v1_1" / "optimization"
        intent_path = work_dir / f"{run_id}_simulation_intent.json"
        if intent_path.exists():
            raise OptimizationError(
                "existing optimization simulation must be recovered"
            )
        gateway = PlatformCasePort(gateway, CaseBinding(case_key=run_id, run_id=run_id))
        source = self.sources.resolve(
            alpha_id=alpha_id,
            objective=objective,
            region=region,
            run_id=run_id,
            expected_settings=expected_settings,
            expected_dataset=expected_dataset,
            execution_context=execution_context,
        )
        resolved = source.materialize()
        source_info, details = resolved["info"], resolved["details"]
        settings, family = resolved["settings"], resolved["family"]
        dataset_id = resolved["dataset_id"]
        store = self.records
        proposed = self.planner.construct(
            source=source,
            objective=objective,
            research_id=active_research_id,
            run_id=run_id,
            ppa_profile=ppa_profile,
            selection_evidence=selection_evidence,
            execution_context=execution_context,
        )
        proposal, research = proposed.proposal, proposed.research
        expression = proposal.get("expression")
        selection, combo = proposal.get("selection"), proposal.get("combo")
        proposal_sha256 = proposed.proposal_sha256
        candidate_definition_sha256 = proposed.definition_sha256
        if proposed.duplicate:
            return {
                "status": "DUPLICATE_PROPOSAL_BLOCKED",
                "workflow": "optimization",
                "run_id": run_id,
                "source_alpha_id": alpha_id,
                "proposal_sha256": proposal_sha256,
                "candidate_definition_sha256": candidate_definition_sha256,
                "simulation_invoked": False,
                "alpha_submission_invoked": False,
            }
        if stop_flag is not None and stop_flag.exists():
            return {
                "status": "USER_STOPPED",
                "workflow": "optimization",
                "run_id": run_id,
                "source_alpha_id": alpha_id,
                "proposal_sha256": proposal_sha256,
                "candidate_definition_sha256": candidate_definition_sha256,
                "simulation_invoked": False,
                "alpha_submission_invoked": False,
            }
        branch_info = self.branches.create(
            source_ref=source_info["source_ref"],
            objective=objective,
            rationale=proposal["rationale"],
            changes=proposal["changes"],
            effective_settings=settings,
        )
        branch = store.get("candidate_branch", branch_info["branch_id"])
        branch.update(
            proposal_sha256=proposal_sha256,
            candidate_definition_sha256=candidate_definition_sha256,
            research_id=active_research_id,
        )
        _put_advanced(store, branch)
        _emit(
            execution_context,
            "optimization.candidate_branch_created",
            run_id=run_id,
            branch_id=branch_info["branch_id"],
            source_alpha_id=alpha_id,
            branch_ref=branch_info["branch_ref"],
        )
        prereg_path = (
            root / "state" / "research_v1_1" / "optimization" / f"{run_id}_prereg.json"
        )
        atomic_write_json(
            prereg_path,
            {
                "source": source_info,
                "proposal": proposal,
                "dataset_id": dataset_id,
                "settings": settings,
                "registered_at": _now(),
            },
        )
        batch_id = (
            datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex[:8]
        )
        branch.update(batch_id=batch_id, prereg_ref=str(prereg_path))
        _put_advanced(store, branch)
        if family == "regular":
            request = {
                "dataset_id": dataset_id,
                "label": "production",
                "origin_alpha_id": alpha_id,
                "variants": [
                    {
                        "name": "optimization_candidate",
                        "expression": expression,
                        "research": research,
                    }
                ],
            }
        else:
            request = {"selection": selection, "combo": combo, "research": research}
        if preparation_handoff is not None:
            # A validated optimization candidate is produced in-process and
            # handed to orchestration BEFORE any Simulation Intent or POST.
            # The manifest builder binds it to a fresh Task and persists it.
            if not callable(preparation_handoff):
                raise OptimizationError("preparation handoff must be callable")
            candidate_request = dict(request)
            candidate_request["origin_alpha_id"] = alpha_id
            prepared_manifest = preparation_handoff(
                {
                    "run_id": run_id,
                    "batch_id": batch_id,
                    "request": candidate_request,
                    "settings": settings,
                }
            )
            branch.update(
                status="awaiting_independent_authorization",
                prereg_ref=str(prereg_path),
                simulation_intent_ref=None,
            )
            _put_advanced(store, branch)
            return {
                "status": "AWAITING_INDEPENDENT_AUTHORIZATION",
                "workflow": "optimization",
                "run_id": run_id,
                "batch_id": batch_id,
                "manifest": prepared_manifest,
                "proposal_sha256": proposal_sha256,
                "candidate_definition_sha256": candidate_definition_sha256,
                "simulation_invoked": False,
                "alpha_submission_invoked": False,
            }
        check_cache = getattr(self.gateway, "check_simulation_cache", None)
        if family == "regular" and callable(check_cache):
            check_cache(
                settings=settings,
                expressions=[expression],
                **gateway.binding.parameters,
            )
        if stop_flag is not None and stop_flag.exists():
            branch.update(status="user_stopped", prereg_ref=str(prereg_path))
            _put_advanced(store, branch)
            return {
                "status": "USER_STOPPED",
                "workflow": "optimization",
                "run_id": run_id,
                "branch_id": branch["branch_id"],
                "proposal_sha256": proposal_sha256,
                "candidate_definition_sha256": candidate_definition_sha256,
                "simulation_invoked": False,
                "alpha_submission_invoked": False,
            }
        self.simulation.prepare(
            intent_path,
            workflow="optimization",
            run_id=run_id,
            batch_id=batch_id,
            request=request,
            settings=settings,
        )
        _emit(
            execution_context,
            "optimization.simulation_intent_prepared",
            run_id=run_id,
            batch_id=batch_id,
            simulation_intent_ref=str(intent_path),
            branch_id=branch["branch_id"],
        )
        if execution_context is not None:
            bind_target = execution_context.get("bind_recovery_target")
            if callable(bind_target):
                bind_target("simulation_intent", intent_path)
        branch.update(
            status="simulation_prepared",
            prereg_ref=str(prereg_path),
            simulation_intent_ref=str(intent_path),
        )
        _put_advanced(store, branch)
        _emit(
            execution_context,
            "optimization.simulation_posting",
            run_id=run_id,
            batch_id=batch_id,
            simulation_intent_ref=str(intent_path),
        )
        branch.update(
            status="simulation_posting",
            simulation_invoked=True,
            alpha_submission_invoked=False,
        )
        _put_advanced(store, branch)
        response_path = prereg_path.with_name(f"{run_id}_response.json")
        try:
            response = self.simulation.submit(intent_path, response_path=response_path)
            result = response.result
        except Exception:
            branch.update(status="outcome_unknown")
            _put_advanced(store, branch)
            _emit(
                execution_context,
                "optimization.simulation_outcome_unknown",
                run_id=run_id,
                batch_id=batch_id,
                branch_id=branch["branch_id"],
                simulation_intent_ref=str(intent_path),
            )
            raise
        _emit(
            execution_context,
            "optimization.simulation_response_received",
            run_id=run_id,
            batch_id=batch_id,
            response_ref=str(response_path),
            response_sha256=response.response_sha256,
        )
        readback_path = prereg_path.with_name(f"{run_id}_readback.json")
        try:
            rows = self.simulation.accept_readback(
                intent_path,
                response,
                receipt_path=readback_path,
                source_alpha_id=alpha_id,
            ).rows
        except SimulationReadbackError as exc:
            branch.update(status="outcome_unknown", updated_at=_now())
            _put_advanced(store, branch)
            raise OptimizationError(
                "candidate simulation readback is incomplete"
            ) from exc
        _emit(
            execution_context,
            "optimization.simulation_readback_completed",
            run_id=run_id,
            batch_id=batch_id,
            candidate_alpha_id=rows[0]["alpha_id"],
            readback_ref=str(readback_path),
        )
        # Re-read the source definition after simulation. Performance metrics may
        # change independently, so compare only identity, family, settings and code.
        latest_source = gateway.call("get_alpha_details", alpha_id=alpha_id)
        if (
            not isinstance(latest_source, dict)
            or _source_properties_digest(latest_source)
            != source_info["source_properties_sha256"]
        ):
            branch.update(
                status="source_integrity_unresolved",
                receipt_ref=str(readback_path),
                simulation_intent_ref=str(intent_path),
                candidate_alpha_id=rows[0]["alpha_id"],
                unresolved=["source_alpha_definition_changed_or_unreadable"],
            )
            _put_advanced(store, branch)
            raise OptimizationError(
                "source Alpha definition could not be verified unchanged after simulation"
            )
        _emit(
            execution_context,
            "optimization.source_integrity_verified",
            run_id=run_id,
            source_alpha_id=alpha_id,
            source_properties_sha256=source_info["source_properties_sha256"],
        )
        audit_path = prereg_path.with_name(f"{run_id}_audit.json")
        audit = record_pending_audit(
            rows[0]["details"], workflow="optimization", source=details
        )
        audit["source_properties_sha256"] = source_info["source_properties_sha256"]
        audit["source_snapshot_sha256"] = source_info["details_sha256"]
        atomic_write_json(audit_path, audit)
        report_path = prereg_path.with_name(f"{run_id}_optimization_report.json")
        report = {
            "schema_version": 1,
            "workflow": "optimization",
            "source_alpha_id": alpha_id,
            "source_type": family,
            "source_ref": source_info["source_ref"],
            "source_snapshot_ref": source_info["snapshot_ref"],
            "source_snapshot_sha256": source_info["details_sha256"],
            "source_properties_sha256": source_info["source_properties_sha256"],
            "candidate_branch_id": branch["branch_id"],
            "research_id": active_research_id,
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "candidate_alpha_id": rows[0]["alpha_id"],
            "objective": objective,
            "hypothesis": proposal["hypothesis"],
            "rationale": proposal["rationale"],
            "changes": proposal["changes"],
            "effective_settings": settings,
            "dataset_id": dataset_id,
            "simulation_intent_ref": str(intent_path),
            "readback_ref": str(readback_path),
            "audit_ref": str(audit_path),
            "source_unchanged_verified": True,
            "candidate_status": "simulated_pending_audit",
            "pending": audit["pending"],
            "created_at": _now(),
        }
        atomic_write_json(report_path, report)
        qualification = self.qualification.qualify_live(
            workflow="optimization",
            alpha_id=rows[0]["alpha_id"],
            candidate_ref=branch["branch_id"],
            source_ref=str(report_path),
            evidence_refs={
                "source_snapshot": source_info["snapshot_ref"],
                "simulation_intent": str(intent_path),
                "readback": str(readback_path),
                "audit": str(audit_path),
                "optimization_report": str(report_path),
            },
            fallback_details=rows[0].get("details"),
        ).to_record()
        candidate_record = store.get("candidate", qualification["candidate_id"])
        policy_sha256 = candidate_record.get("policy_sha256")
        report["candidate_id"] = qualification["candidate_id"]
        report["candidate_status"] = qualification["candidate_status"]
        report["preferred_status"] = qualification["preferred"]["status"]
        report["candidate_record_ref"] = qualification["candidate_ref"]
        report["preferred_record_ref"] = qualification["preferred_ref"]
        _emit(
            execution_context,
            "optimization.qualification_completed",
            run_id=run_id,
            source_alpha_id=alpha_id,
            candidate_alpha_id=rows[0]["alpha_id"],
            candidate_id=qualification["candidate_id"],
            candidate_status=qualification["candidate_status"],
            preferred_status=qualification["preferred"]["status"],
            candidate_ref=qualification["candidate_ref"],
            preferred_ref=qualification["preferred_ref"],
        )
        atomic_write_json(report_path, report)
        branch.update(
            status="candidate_evaluated",
            receipt_ref=str(readback_path),
            simulation_intent_ref=str(intent_path),
            response_ref=str(response_path),
            audit_ref=str(audit_path),
            runner=result.get("runner"),
            report_ref=str(report_path),
            candidate_alpha_id=rows[0]["alpha_id"],
            candidate_id=qualification["candidate_id"],
            candidate_status=qualification["candidate_status"],
            preferred_status=qualification["preferred"]["status"],
            policy_sha256=policy_sha256,
            candidate_record_ref=qualification["candidate_ref"],
            preferred_record_ref=qualification["preferred_ref"],
            budget={
                "limits": {"experiments": 1},
                "reserved": {"experiments": 0},
                "used": {"experiments": 1},
            },
            source_unchanged_verified=True,
        )
        _put_advanced(store, branch)
        return {
            "branch_id": branch["branch_id"],
            "branch_ref": branch_info["branch_ref"],
            "source_alpha_id": alpha_id,
            "candidate_alpha_id": rows[0]["alpha_id"],
            "candidate_id": qualification["candidate_id"],
            "candidate_status": qualification["candidate_status"],
            "preferred_status": qualification["preferred"]["status"],
            "policy_sha256": policy_sha256,
            "candidate_ref": qualification["candidate_ref"],
            "preferred_ref": qualification["preferred_ref"],
            "batch_id": batch_id,
            "prereg_ref": str(prereg_path),
            "simulation_intent_ref": str(intent_path),
            "response_ref": str(response_path),
            "receipt_ref": str(readback_path),
            "readback_ref": str(readback_path),
            "audit_ref": str(audit_path),
            "report_ref": str(report_path),
            "source_unchanged_verified": True,
            "simulation_invoked": True,
            "alpha_submission_invoked": False,
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "status": branch["status"],
        }
