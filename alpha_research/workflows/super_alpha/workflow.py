"""Super Alpha research proposal, native validation and qualification."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from alpha_research.knowledge import KnowledgeService
from alpha_research.integrations.model import DecisionRecorder
from alpha_research.state.store import atomic_write_json
from alpha_research.expressions.super_alpha import SuperScopeError, validate_super_expressions
from alpha_research.qualification.pending_audit import record_pending_audit
from alpha_research.simulation.intent import (
    create_simulation_intent, transition_simulation_intent, valid_single_readback,
)
from alpha_research.state.records import ResearchRecordStore
from alpha_research.qualification.service import CandidateQualificationService
from alpha_research.workflows.iteration import is_stop_requested
from alpha_research.workflows.super_alpha.contracts import _emit, _prior_super_findings
from alpha_research.workflows.super_alpha.preparation import prepare_super_run


def run_super_research(gateway, model, config: dict, state_root: Path, *,
                       region: str, objective: str, delay: int | None = None,
                       execution_context=None, preparation_handoff=None,
                       research_id=None, stop_flag=None):
    """Generate a Super candidate; optionally stop before Simulation for handoff."""
    run_id = uuid4().hex
    active_research_id = research_id or f"super:{run_id}"
    if execution_context is not None:
        bind_identity = execution_context.get("bind_research_identity")
        if callable(bind_identity):
            bind_identity(active_research_id)
    gateway.call("set_case", case_key=run_id, run_id=run_id)
    _emit(execution_context, "super.research_started", run_id=run_id,
          region=region, delay=delay)
    prepared = prepare_super_run(
        gateway, state_root, region=region, objective=objective,
        delay=delay, run_id=run_id)
    _emit(execution_context, "super.platform_preflight_completed",
          run_id=run_id, status=prepared.get("status"),
          record_ref=prepared.get("record_ref"),
          eligible_alpha_count=prepared.get("eligible_alpha_count"),
          unresolved_count=prepared.get("unresolved_count"))
    run_path = Path(prepared["record_ref"])
    run = json.loads(run_path.read_text(encoding="utf-8"))
    store = ResearchRecordStore(state_root)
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
    operators = gateway.call("get_operators")
    if not isinstance(operators, list):
        raise SuperScopeError("live operator catalog is unavailable")
    root = Path(state_root).resolve()
    knowledge = KnowledgeService(root / "state", root / "runs", config)
    prior_super_findings = _prior_super_findings(
        store, region, objective, exclude_run_id=run_id)
    context = {
        "objective": objective, "scope": {"region": region, "delay": delay},
        "active_submitted_pool": run["active_submitted_pool"],
        "prior_super_findings": prior_super_findings,
        "platform_super_schema": run["platform_super_schema"],
        "allowed_delays": run["allowed_delays"],
        "operator_catalog": [row for row in operators if isinstance(row, dict)
                             and isinstance(row.get("scope"), list)
                             and any(scope in row["scope"] for scope in
                                     ("SELECTION", "COMBO"))],
    }
    rule_pack = knowledge.build_pack("construct_super", context)
    pack_path = run_path.with_name(f"{run_id}_knowledge_pack.json")
    atomic_write_json(pack_path, rule_pack)
    _emit(execution_context, "super.knowledge_pack_persisted",
          run_id=run_id, knowledge_pack_ref=str(pack_path))
    recorder = DecisionRecorder(
        model, root / "state", governance=config.get("model_governance")
    )
    recorder.begin_session(research_id=active_research_id)
    proposal = recorder.complete_json(
        "construct_super", {**context, "knowledge_pack": rule_pack},
        knowledge_pack_ref=str(pack_path))
    _emit(execution_context, "super.proposal_generated", run_id=run_id,
          model_session_id=recorder.session_id,
          model_call_id=recorder.call_id,
          proposal_sha256=__import__("hashlib").sha256(json.dumps(
              proposal, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest(),
          knowledge_pack_ref=str(pack_path),
          prior_super_finding_count=len(prior_super_findings))
    for key in ("selection", "combo", "hypothesis", "rationale",
                "failure_criterion"):
        if not isinstance(proposal.get(key), str) or not proposal[key].strip():
            raise SuperScopeError(f"Super proposal lacks {key}")
    settings = proposal.get("settings")
    if not isinstance(settings, dict) or settings.get("region") != region:
        raise SuperScopeError("Super proposal changed the required Region")
    if delay is not None and settings.get("delay") != delay:
        raise SuperScopeError("Super proposal changed the required Delay")
    for key in ("universe", "neutralization", "decay", "truncation",
                "pasteurization"):
        fixed = (config.get("scope") or {}).get(key)
        if fixed is not None and settings.get(key) != fixed:
            raise SuperScopeError(f"Super proposal changed configured {key}")
    validation = validate_super_expressions(
        proposal["selection"], proposal["combo"], operators)
    proposal_sha256 = hashlib.sha256(json.dumps(
        proposal, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8")).hexdigest()
    candidate_definition_sha256 = hashlib.sha256(json.dumps(
        {"selection": proposal["selection"], "combo": proposal["combo"],
         "settings": settings}, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8")).hexdigest()
    if any(row.get("candidate_definition_sha256") == candidate_definition_sha256
           for row in prior_super_findings):
        run.update(status="duplicate_proposal_blocked",
                   proposal_sha256=proposal_sha256,
                   candidate_definition_sha256=candidate_definition_sha256)
        atomic_write_json(run_path, run)
        persist_shared(status="duplicate_proposal_blocked",
                       proposal_sha256=proposal_sha256,
                       candidate_definition_sha256=candidate_definition_sha256,
                       unresolved=["duplicate_candidate_definition"])
        return {
            "status": "DUPLICATE_PROPOSAL_BLOCKED", "workflow": "super",
            "run_id": run_id, "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "simulation_invoked": False, "alpha_submission_invoked": False,
            "record_ref": str(run_path)}
    run.update(proposal_sha256=proposal_sha256,
               candidate_definition_sha256=candidate_definition_sha256)
    atomic_write_json(run_path, run)
    persist_shared(proposal_sha256=proposal_sha256,
                   candidate_definition_sha256=candidate_definition_sha256)
    batch_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex[:8]
    prereg = {
        "workflow": "super", "run_id": run_id, "batch_id": batch_id,
        "region": region, "objective": objective, "proposal": proposal,
        "validation": validation, "rule_pack_ref": str(pack_path),
        "platform_pool_observed_at": run["observed_at"],
        "registered_at": datetime.now(timezone.utc).isoformat()}
    prereg_path = run_path.with_name(f"{run_id}_{batch_id}_prereg.json")
    atomic_write_json(prereg_path, prereg)
    _emit(execution_context, "super.proposal_validated", run_id=run_id,
          batch_id=batch_id, validation_status="PASS", prereg_ref=str(prereg_path))
    run["prereg_ref"] = str(prereg_path)
    run["batch_id"] = batch_id
    persist_shared(batch_id=batch_id, prereg_ref=str(prereg_path),
                   proposal_sha256=proposal_sha256,
                   candidate_definition_sha256=candidate_definition_sha256)
    intent_path = run_path.with_name(f"{run_id}_{batch_id}_simulation_intent.json")
    request = {
        "selection": proposal["selection"], "combo": proposal["combo"],
        "research": {key: proposal[key] for key in
                     ("hypothesis", "rationale", "failure_criterion")},
    }
    if preparation_handoff is not None:
        # New two-phase orchestration mode: the domain Agent produced and
        # validated the candidate, but no Simulation Intent/POST is created.
        # The injected orchestration handoff persists the immutable manifest.
        if not callable(preparation_handoff):
            raise SuperScopeError("preparation handoff must be callable")
        prepared_manifest = preparation_handoff({
            "run_id": run_id, "batch_id": batch_id,
            "request": request, "settings": settings})
        run["status"] = "awaiting_independent_authorization"
        run["manifest_ref"] = prepared_manifest.get("manifest_ref")
        atomic_write_json(run_path, run)
        persist_shared(status="awaiting_independent_authorization",
                       budget={"limits": {"experiments": 1},
                               "reserved": {"experiments": 0},
                               "used": {"experiments": 0}})
        return {
            "status": "AWAITING_INDEPENDENT_AUTHORIZATION",
            "workflow": "super", "run_id": run_id, "batch_id": batch_id,
            "manifest": prepared_manifest,
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "simulation_invoked": False, "alpha_submission_invoked": False,
        }
    if is_stop_requested(stop_flag):
        run["status"] = "user_stopped"
        atomic_write_json(run_path, run)
        persist_shared(status="user_stopped",
                       unresolved=["stop_requested_before_simulation"])
        return {
            "status": "USER_STOPPED", "workflow": "super", "run_id": run_id,
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "simulation_invoked": False, "alpha_submission_invoked": False,
            "record_ref": str(run_path)}
    create_simulation_intent(
        intent_path, workflow="super", run_id=run_id, batch_id=batch_id,
        request=request, settings=settings)
    _emit(execution_context, "super.simulation_intent_prepared",
          run_id=run_id, batch_id=batch_id, simulation_intent_ref=str(intent_path))
    if execution_context is not None:
        bind_target = execution_context.get("bind_recovery_target")
        if callable(bind_target):
            bind_target("simulation_intent", intent_path)
    run["simulation_intent_ref"] = str(intent_path)
    run["status"] = "simulation_prepared"
    atomic_write_json(run_path, run)
    persist_shared(status="simulation_prepared",
                   simulation_intent_ref=str(intent_path),
                   budget={"limits": {"experiments": 1},
                           "reserved": {"experiments": 1},
                           "used": {"experiments": 0}})
    transition_simulation_intent(
        intent_path, expected_status="PREPARED", status="POSTING")
    _emit(execution_context, "super.simulation_posting",
          run_id=run_id, batch_id=batch_id, simulation_intent_ref=str(intent_path))
    run["status"] = "simulation_posting"
    run["simulation_invoked"] = True
    run["alpha_submission_invoked"] = False
    atomic_write_json(run_path, run)
    persist_shared(status="simulation_posting", simulation_invoked=True,
                   alpha_submission_invoked=False)
    try:
        result = gateway.call(
            "simulate_super", batch_id=batch_id, settings=settings,
            selection=proposal["selection"], combo=proposal["combo"],
            research=request["research"])
    except Exception:
        transition_simulation_intent(
            intent_path, expected_status="POSTING", status="OUTCOME_UNKNOWN")
        run["status"] = "outcome_unknown"
        atomic_write_json(run_path, run)
        persist_shared(status="outcome_unknown",
                       unresolved=["platform_simulation_outcome_requires_reconciliation"])
        _emit(execution_context, "super.simulation_outcome_unknown",
              run_id=run_id, batch_id=batch_id,
              simulation_intent_ref=str(intent_path))
        raise
    response_bytes = json.dumps(result, ensure_ascii=False, sort_keys=True,
                                default=str).encode("utf-8")
    response_path = run_path.with_name(f"{run_id}_{batch_id}_response.json")
    atomic_write_json(response_path, result)
    transition_simulation_intent(
        intent_path, expected_status="POSTING", status="RESPONSE_RECEIVED",
        response_sha256=__import__("hashlib").sha256(response_bytes).hexdigest(),
        response_ref=str(response_path))
    _emit(execution_context, "super.simulation_response_received",
          run_id=run_id, batch_id=batch_id, response_ref=str(response_path))
    run["response_ref"] = str(response_path)
    atomic_write_json(run_path, run)
    rows = result.get("results") if isinstance(result, dict) else None
    if not valid_single_readback(rows):
        transition_simulation_intent(
            intent_path, expected_status="RESPONSE_RECEIVED", status="OUTCOME_UNKNOWN")
        run["status"] = "outcome_unknown"
        atomic_write_json(run_path, run)
        persist_shared(status="outcome_unknown",
                       unresolved=["simulation_response_missing_alpha_readback"])
        raise SuperScopeError("Super simulation readback is incomplete")
    run["alpha_id"] = rows[0]["alpha_id"]
    run["runner"] = result.get("runner")
    run["readback_ref"] = str(run_path.with_name(f"{run_id}_{batch_id}_readback.json"))
    atomic_write_json(Path(run["readback_ref"]), rows[0])
    _emit(execution_context, "super.simulation_readback_completed",
          run_id=run_id, batch_id=batch_id, alpha_id=run["alpha_id"],
          readback_ref=run["readback_ref"])
    transition_simulation_intent(
        intent_path, expected_status="RESPONSE_RECEIVED", status="READ_BACK",
        receipt_ref=run["readback_ref"])
    audit_path = run_path.with_name(f"{run_id}_{batch_id}_audit.json")
    atomic_write_json(audit_path, record_pending_audit(
        rows[0]["details"], workflow="super"))
    _emit(execution_context, "super.audit_persisted",
          run_id=run_id, alpha_id=run["alpha_id"], audit_ref=str(audit_path))
    run["audit_ref"] = str(audit_path)
    run["status"] = "simulated_pending_audit"
    atomic_write_json(run_path, run)
    qualification = CandidateQualificationService(
        gateway, state_root, config).qualify_live(
            workflow="super", alpha_id=run["alpha_id"], candidate_ref=run_id,
            source_ref=str(audit_path),
            evidence_refs={"simulation_intent": str(intent_path),
                           "readback": run["readback_ref"], "audit": str(audit_path),
                           "prereg": str(prereg_path)},
            fallback_details=rows[0].get("details"))
    candidate_record = store.get("candidate", qualification["candidate_id"])
    policy_sha256 = candidate_record.get("policy_sha256")
    _emit(execution_context, "super.qualification_completed",
          run_id=run_id, alpha_id=run["alpha_id"],
          candidate_id=qualification["candidate_id"],
          candidate_status=qualification["candidate_status"],
          preferred_status=qualification["preferred"]["status"],
          candidate_ref=qualification["candidate_ref"],
          preferred_ref=qualification["preferred_ref"])
    run["status"] = "candidate_evaluated"
    run["candidate_id"] = qualification["candidate_id"]
    run["candidate_status"] = qualification["candidate_status"]
    run["preferred_status"] = qualification["preferred"]["status"]
    if isinstance(policy_sha256, str):
        run["policy_sha256"] = policy_sha256
    atomic_write_json(run_path, run)
    persist_shared(status="candidate_evaluated",
                   candidate_alpha_id=run["alpha_id"],
                   candidate_id=qualification["candidate_id"],
                   candidate_status=qualification["candidate_status"],
                   preferred_status=qualification["preferred"]["status"],
                   policy_sha256=policy_sha256,
                   candidate_record_ref=qualification["candidate_ref"],
                   preferred_record_ref=qualification["preferred_ref"],
                   readback_ref=run["readback_ref"], audit_ref=str(audit_path),
                   budget={"limits": {"experiments": 1},
                           "reserved": {"experiments": 0},
                           "used": {"experiments": 1}})
    return {"run_id": run_id, "alpha_id": run["alpha_id"],
            "candidate_id": qualification["candidate_id"],
            "candidate_status": qualification["candidate_status"],
            "preferred_status": qualification["preferred"]["status"],
            "policy_sha256": policy_sha256,
            "candidate_ref": qualification["candidate_ref"],
            "preferred_ref": qualification["preferred_ref"],
            "batch_id": batch_id, "prereg_ref": str(prereg_path),
            "simulation_intent_ref": str(intent_path),
            "response_ref": str(response_path),
            "receipt_ref": run.get("readback_ref"), "audit_ref": str(audit_path),
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "simulation_invoked": True, "alpha_submission_invoked": False,
            "status": run["status"], "record_ref": str(run_path)}

