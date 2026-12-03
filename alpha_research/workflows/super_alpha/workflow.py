"""Super Alpha research proposal, native validation and qualification."""

from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

from alpha_research.state.store import atomic_write_json
from alpha_research.expressions.super_alpha import SuperScopeError
from alpha_research.qualification.pending_audit import record_pending_audit
from alpha_research.simulation.coordinator import SimulationReadbackError
from alpha_research.workflows.iteration import is_stop_requested
from alpha_research.workflows.super_alpha.contracts import _emit


class SuperWorkflow:
    def __init__(
        self,
        *,
        simulation,
        gateway,
        records,
        proposals,
        qualification,
        stop_flag,
        scope_resolver,
        state_root,
    ):
        self.simulation = simulation
        self.gateway = gateway
        self.records = records
        self.proposals = proposals
        self.qualification = qualification
        self.stop_flag = stop_flag
        self.scope_resolver = scope_resolver
        self.state_root = Path(state_root).resolve()

    def execute(
        self,
        *,
        region: str,
        objective: str,
        delay: int | None = None,
        execution_context=None,
        preparation_handoff=None,
        research_id=None,
    ):
        """Generate a Super candidate; optionally stop before Simulation for handoff."""
        gateway, stop_flag = self.gateway, self.stop_flag
        run_id = uuid4().hex
        active_research_id = research_id or f"super:{run_id}"
        if execution_context is not None:
            bind_identity = execution_context.get("bind_research_identity")
            if callable(bind_identity):
                bind_identity(active_research_id)
        gateway.call("set_case", case_key=run_id, run_id=run_id)
        _emit(
            execution_context,
            "super.research_started",
            run_id=run_id,
            region=region,
            delay=delay,
        )
        prepared = self.scope_resolver.prepare(
            region=region, objective=objective, delay=delay, run_id=run_id
        )
        _emit(
            execution_context,
            "super.platform_preflight_completed",
            run_id=run_id,
            status=prepared.get("status"),
            record_ref=prepared.get("record_ref"),
            eligible_alpha_count=prepared.get("eligible_alpha_count"),
            unresolved_count=prepared.get("unresolved_count"),
        )
        run_path = Path(prepared["record_ref"])
        run = json.loads(run_path.read_text(encoding="utf-8"))
        store = self.records
        shared = store.get("super_run", run_id)

        def persist_shared(**changes):
            nonlocal shared
            previous = shared["updated_at"]
            now = datetime.now(timezone.utc)
            last = datetime.fromisoformat(previous)
            if now <= last:
                from datetime import timedelta

                now = last + timedelta(microseconds=1)
            shared.update(changes)
            shared["updated_at"] = now.isoformat()
            store.put("super_run", shared, expected_updated_at=previous)

        run["research_id"] = active_research_id
        atomic_write_json(run_path, run)
        persist_shared(research_id=active_research_id)
        if prepared["status"] != "prepared":
            return prepared
        proposed = self.proposals.construct(
            run=run,
            run_path=run_path,
            region=region,
            objective=objective,
            delay=delay,
            research_id=active_research_id,
            execution_context=execution_context,
        )
        proposal, validation = proposed.proposal, proposed.validation
        settings, pack_path = proposal["settings"], proposed.pack_path
        proposal_sha256 = proposed.proposal_sha256
        candidate_definition_sha256 = proposed.definition_sha256
        if proposed.duplicate:
            run.update(
                status="duplicate_proposal_blocked",
                proposal_sha256=proposal_sha256,
                candidate_definition_sha256=candidate_definition_sha256,
            )
            atomic_write_json(run_path, run)
            persist_shared(
                status="duplicate_proposal_blocked",
                proposal_sha256=proposal_sha256,
                candidate_definition_sha256=candidate_definition_sha256,
                unresolved=["duplicate_candidate_definition"],
            )
            return {
                "status": "DUPLICATE_PROPOSAL_BLOCKED",
                "workflow": "super",
                "run_id": run_id,
                "proposal_sha256": proposal_sha256,
                "candidate_definition_sha256": candidate_definition_sha256,
                "simulation_invoked": False,
                "alpha_submission_invoked": False,
                "record_ref": str(run_path),
            }
        run.update(
            proposal_sha256=proposal_sha256,
            candidate_definition_sha256=candidate_definition_sha256,
        )
        atomic_write_json(run_path, run)
        persist_shared(
            proposal_sha256=proposal_sha256,
            candidate_definition_sha256=candidate_definition_sha256,
        )
        batch_id = (
            datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex[:8]
        )
        prereg = {
            "workflow": "super",
            "run_id": run_id,
            "batch_id": batch_id,
            "region": region,
            "objective": objective,
            "proposal": proposal,
            "validation": validation,
            "rule_pack_ref": str(pack_path),
            "platform_pool_observed_at": run["observed_at"],
            "registered_at": datetime.now(timezone.utc).isoformat(),
        }
        prereg_path = run_path.with_name(f"{run_id}_{batch_id}_prereg.json")
        atomic_write_json(prereg_path, prereg)
        _emit(
            execution_context,
            "super.proposal_validated",
            run_id=run_id,
            batch_id=batch_id,
            validation_status="PASS",
            prereg_ref=str(prereg_path),
        )
        run["prereg_ref"] = str(prereg_path)
        run["batch_id"] = batch_id
        persist_shared(
            batch_id=batch_id,
            prereg_ref=str(prereg_path),
            proposal_sha256=proposal_sha256,
            candidate_definition_sha256=candidate_definition_sha256,
        )
        intent_path = run_path.with_name(f"{run_id}_{batch_id}_simulation_intent.json")
        request = {
            "selection": proposal["selection"],
            "combo": proposal["combo"],
            "research": {
                key: proposal[key]
                for key in ("hypothesis", "rationale", "failure_criterion")
            },
        }
        if preparation_handoff is not None:
            # New two-phase orchestration mode: the domain Agent produced and
            # validated the candidate, but no Simulation Intent/POST is created.
            # The injected orchestration handoff persists the immutable manifest.
            if not callable(preparation_handoff):
                raise SuperScopeError("preparation handoff must be callable")
            prepared_manifest = preparation_handoff(
                {
                    "run_id": run_id,
                    "batch_id": batch_id,
                    "request": request,
                    "settings": settings,
                }
            )
            run["status"] = "awaiting_independent_authorization"
            run["manifest_ref"] = prepared_manifest.get("manifest_ref")
            atomic_write_json(run_path, run)
            persist_shared(
                status="awaiting_independent_authorization",
                budget={
                    "limits": {"experiments": 1},
                    "reserved": {"experiments": 0},
                    "used": {"experiments": 0},
                },
            )
            return {
                "status": "AWAITING_INDEPENDENT_AUTHORIZATION",
                "workflow": "super",
                "run_id": run_id,
                "batch_id": batch_id,
                "manifest": prepared_manifest,
                "proposal_sha256": proposal_sha256,
                "candidate_definition_sha256": candidate_definition_sha256,
                "simulation_invoked": False,
                "alpha_submission_invoked": False,
            }
        if is_stop_requested(stop_flag):
            run["status"] = "user_stopped"
            atomic_write_json(run_path, run)
            persist_shared(
                status="user_stopped", unresolved=["stop_requested_before_simulation"]
            )
            return {
                "status": "USER_STOPPED",
                "workflow": "super",
                "run_id": run_id,
                "proposal_sha256": proposal_sha256,
                "candidate_definition_sha256": candidate_definition_sha256,
                "simulation_invoked": False,
                "alpha_submission_invoked": False,
                "record_ref": str(run_path),
            }
        self.simulation.prepare(
            intent_path,
            workflow="super",
            run_id=run_id,
            batch_id=batch_id,
            request=request,
            settings=settings,
        )
        _emit(
            execution_context,
            "super.simulation_intent_prepared",
            run_id=run_id,
            batch_id=batch_id,
            simulation_intent_ref=str(intent_path),
        )
        if execution_context is not None:
            bind_target = execution_context.get("bind_recovery_target")
            if callable(bind_target):
                bind_target("simulation_intent", intent_path)
        run["simulation_intent_ref"] = str(intent_path)
        run["status"] = "simulation_prepared"
        atomic_write_json(run_path, run)
        persist_shared(
            status="simulation_prepared",
            simulation_intent_ref=str(intent_path),
            budget={
                "limits": {"experiments": 1},
                "reserved": {"experiments": 1},
                "used": {"experiments": 0},
            },
        )
        _emit(
            execution_context,
            "super.simulation_posting",
            run_id=run_id,
            batch_id=batch_id,
            simulation_intent_ref=str(intent_path),
        )
        run["status"] = "simulation_posting"
        run["simulation_invoked"] = True
        run["alpha_submission_invoked"] = False
        atomic_write_json(run_path, run)
        persist_shared(
            status="simulation_posting",
            simulation_invoked=True,
            alpha_submission_invoked=False,
        )
        response_path = run_path.with_name(f"{run_id}_{batch_id}_response.json")
        try:
            response = self.simulation.submit(intent_path, response_path=response_path)
            result = response.result
        except Exception:
            run["status"] = "outcome_unknown"
            atomic_write_json(run_path, run)
            persist_shared(
                status="outcome_unknown",
                unresolved=["platform_simulation_outcome_requires_reconciliation"],
            )
            _emit(
                execution_context,
                "super.simulation_outcome_unknown",
                run_id=run_id,
                batch_id=batch_id,
                simulation_intent_ref=str(intent_path),
            )
            raise
        _emit(
            execution_context,
            "super.simulation_response_received",
            run_id=run_id,
            batch_id=batch_id,
            response_ref=str(response_path),
        )
        run["response_ref"] = str(response_path)
        atomic_write_json(run_path, run)
        receipt_path = run_path.with_name(f"{run_id}_{batch_id}_readback.json")
        try:
            rows = self.simulation.accept_readback(
                intent_path, response, receipt_path=receipt_path
            ).rows
        except SimulationReadbackError as exc:
            run["status"] = "outcome_unknown"
            atomic_write_json(run_path, run)
            persist_shared(
                status="outcome_unknown",
                unresolved=["simulation_response_missing_alpha_readback"],
            )
            raise SuperScopeError("Super simulation readback is incomplete") from exc
        run["alpha_id"] = rows[0]["alpha_id"]
        run["runner"] = result.get("runner")
        run["readback_ref"] = str(
            run_path.with_name(f"{run_id}_{batch_id}_readback.json")
        )
        _emit(
            execution_context,
            "super.simulation_readback_completed",
            run_id=run_id,
            batch_id=batch_id,
            alpha_id=run["alpha_id"],
            readback_ref=run["readback_ref"],
        )
        audit_path = run_path.with_name(f"{run_id}_{batch_id}_audit.json")
        atomic_write_json(
            audit_path, record_pending_audit(rows[0]["details"], workflow="super")
        )
        _emit(
            execution_context,
            "super.audit_persisted",
            run_id=run_id,
            alpha_id=run["alpha_id"],
            audit_ref=str(audit_path),
        )
        run["audit_ref"] = str(audit_path)
        run["status"] = "simulated_pending_audit"
        atomic_write_json(run_path, run)
        qualification = self.qualification.qualify_live(
            workflow="super",
            alpha_id=run["alpha_id"],
            candidate_ref=run_id,
            source_ref=str(audit_path),
            evidence_refs={
                "simulation_intent": str(intent_path),
                "readback": run["readback_ref"],
                "audit": str(audit_path),
                "prereg": str(prereg_path),
            },
            fallback_details=rows[0].get("details"),
        )
        candidate_record = store.get("candidate", qualification["candidate_id"])
        policy_sha256 = candidate_record.get("policy_sha256")
        _emit(
            execution_context,
            "super.qualification_completed",
            run_id=run_id,
            alpha_id=run["alpha_id"],
            candidate_id=qualification["candidate_id"],
            candidate_status=qualification["candidate_status"],
            preferred_status=qualification["preferred"]["status"],
            candidate_ref=qualification["candidate_ref"],
            preferred_ref=qualification["preferred_ref"],
        )
        run["status"] = "candidate_evaluated"
        run["candidate_id"] = qualification["candidate_id"]
        run["candidate_status"] = qualification["candidate_status"]
        run["preferred_status"] = qualification["preferred"]["status"]
        if isinstance(policy_sha256, str):
            run["policy_sha256"] = policy_sha256
        atomic_write_json(run_path, run)
        persist_shared(
            status="candidate_evaluated",
            candidate_alpha_id=run["alpha_id"],
            candidate_id=qualification["candidate_id"],
            candidate_status=qualification["candidate_status"],
            preferred_status=qualification["preferred"]["status"],
            policy_sha256=policy_sha256,
            candidate_record_ref=qualification["candidate_ref"],
            preferred_record_ref=qualification["preferred_ref"],
            readback_ref=run["readback_ref"],
            audit_ref=str(audit_path),
            budget={
                "limits": {"experiments": 1},
                "reserved": {"experiments": 0},
                "used": {"experiments": 1},
            },
        )
        return {
            "run_id": run_id,
            "alpha_id": run["alpha_id"],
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
            "receipt_ref": run.get("readback_ref"),
            "audit_ref": str(audit_path),
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "simulation_invoked": True,
            "alpha_submission_invoked": False,
            "status": run["status"],
            "record_ref": str(run_path),
        }
