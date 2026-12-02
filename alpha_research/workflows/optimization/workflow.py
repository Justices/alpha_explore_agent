"""Optimization research workflow and candidate qualification."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from alpha_research.state.store import atomic_write_json
from alpha_research.knowledge import KnowledgeService
from alpha_research.integrations.model import DecisionRecorder
from alpha_research.simulation.matching import SETTING_KEYS
from alpha_research.expressions.validator import (
    Parser, ParseError, NON_FIELD_IDENTS, walk, validate, regular_operator_names,
)
from alpha_research.expressions.super_alpha import validate_super_expressions
from alpha_research.qualification.pending_audit import record_pending_audit
from alpha_research.state.records import ResearchRecordStore
from alpha_research.qualification.service import CandidateQualificationService
from alpha_research.simulation.intent import (
    create_simulation_intent, transition_simulation_intent, valid_single_readback,
)
from alpha_research.workflows.optimization.contracts import (
    _emit, OptimizationError, _now, _digest, _code,
    _source_properties, _source_properties_digest,
    _prior_optimization_findings, _put_advanced, _fields,
    _effective_settings, _source_dataset,
)
from alpha_research.workflows.optimization.source import prepare_source
from alpha_research.workflows.optimization.branch import create_branch


def run_optimization(gateway, model, config: dict, state_root: Path, *,
                     alpha_id: str, objective: str, region: str | None = None,
                     execution_context=None, run_id=None, research_id=None, expected_dataset=None,
                     expected_settings=None, ppa_profile=False,
                     selection_evidence=None, stop_flag=None,
                     preparation_handoff=None):
    """Prepare a candidate or (without handoff) run the legacy domain workflow."""
    if not isinstance(objective, str) or not objective.strip():
        raise OptimizationError("optimization objective is required")
    run_id = run_id or uuid4().hex
    active_research_id = research_id or f"optimization:{run_id}"
    if execution_context is not None:
        bind_identity = execution_context.get("bind_research_identity")
        if callable(bind_identity):
            bind_identity(active_research_id)
    _emit(execution_context, "optimization.research_started",
          run_id=run_id, source_alpha_id=alpha_id, region=region)
    root = Path(state_root).resolve()
    work_dir = root / "state" / "research_v1_1" / "optimization"
    intent_path = work_dir / f"{run_id}_simulation_intent.json"
    if intent_path.exists():
        raise OptimizationError("existing optimization simulation must be recovered")
    gateway.call("set_case", case_key=run_id, run_id=run_id)
    source_info = prepare_source(gateway, state_root, alpha_id=alpha_id,
                                 objective=objective, region=region)
    _emit(execution_context, "optimization.source_snapshot_captured",
          run_id=run_id, source_alpha_id=alpha_id,
          source_ref=source_info["source_ref"],
          snapshot_ref=source_info["snapshot_ref"],
          details_sha256=source_info["details_sha256"],
          source_properties_sha256=source_info["source_properties_sha256"])
    details = json.loads(Path(source_info["snapshot_ref"]).read_text(encoding="utf-8"))
    settings = _effective_settings(details)
    family = source_info["source_type"]
    if expected_settings is not None and (
            family != "regular" or any(settings.get(key) != value
                                       for key, value in expected_settings.items()
                                       if key != "test_period" or key in settings)):
        raise OptimizationError("optimization source does not match the Dataset backtest settings")
    if expected_settings is not None:
        # BRAIN can omit testPeriod from Alpha details. Preserve the setting
        # recorded in the original simulation receipt in that case.
        settings = {**expected_settings, **settings}
    operators = gateway.call("get_operators")
    if not isinstance(operators, list) or not operators:
        raise OptimizationError("live operator catalog is unavailable")
    dataset_id, fields = None, None
    if family == "regular":
        source_expression = _code(details["regular"])
        source_fields = _fields(source_expression)
        if not source_fields:
            raise OptimizationError("source Regular fields cannot be resolved")
        dataset_id, fields = _source_dataset(gateway, settings, source_fields, expected_dataset)
    else:
        source_expression = None
        source_fields = []
    knowledge = KnowledgeService(root / "state", root / "runs", config)
    store = ResearchRecordStore(state_root)
    prior_optimization_findings = _prior_optimization_findings(store, source_info)
    context = {"objective": objective, "source_alpha": details,
               "source_type": family, "source_fields": source_fields,
               "verified_dataset_id": dataset_id,
               "prior_optimization_findings": prior_optimization_findings,
               "live_operator_catalog": operators}
    if selection_evidence is not None:
        context["dataset_attribution_selection_reason"] = selection_evidence
    if ppa_profile:
        context["ppa_expression_limits"] = {"operators": 8, "fields": 3}
    pack = knowledge.build_pack("optimize_alpha", context)
    pack_path = root / "state" / "research_v1_1" / "optimization" / f"{run_id}_knowledge.json"
    atomic_write_json(pack_path, pack)
    _emit(execution_context, "optimization.knowledge_pack_persisted",
          run_id=run_id, knowledge_pack_ref=str(pack_path),
          dataset_id=dataset_id)
    recorder = DecisionRecorder(
        model, root / "state", governance=config.get("model_governance")
    )
    recorder.begin_session(research_id=active_research_id)
    proposal = recorder.complete_json("optimize_alpha", {**context, "knowledge_pack": pack},
                                      knowledge_pack_ref=str(pack_path))
    _emit(execution_context, "optimization.proposal_generated",
          run_id=run_id, model_session_id=recorder.session_id,
          model_call_id=recorder.call_id,
          proposal_sha256=_digest(proposal), knowledge_pack_ref=str(pack_path),
          prior_optimization_finding_count=len(prior_optimization_findings))
    for key in ("rationale", "hypothesis", "failure_criterion"):
        if not isinstance(proposal.get(key), str) or not proposal[key].strip():
            raise OptimizationError(f"optimization proposal lacks {key}")
    if not isinstance(proposal.get("changes"), list) or not proposal["changes"]:
        raise OptimizationError("optimization changes are missing")
    if family == "regular":
        expression = proposal.get("expression")
        if not isinstance(expression, str) or not expression.strip():
            raise OptimizationError("Regular candidate expression is missing")
        if expression.strip() == source_expression.strip():
            raise OptimizationError("Regular candidate repeats the source expression")
        if not set(_fields(expression)) <= set(source_fields):
            raise OptimizationError("candidate introduced fields outside the source")
        catalog = {}
        for row in fields:
            if isinstance(row, dict) and row.get("id") in source_fields:
                owner = row.get("dataset")
                owner = owner.get("id") if isinstance(owner, dict) else owner
                catalog[row["id"]] = {"dataset": owner, "type": row.get("type")}
        verdict = validate(expression, dataset_id, catalog,
                           regular_operator_names(operators),
                           operator_definitions=operators)
        if verdict["verdict"] != "PASS" or not verdict["fields"]:
            raise OptimizationError("Regular candidate failed local validation")
        if ppa_profile and (verdict["operator_count"] > 8 or len(verdict["fields"]) > 3):
            raise OptimizationError("Regular candidate exceeds the PPA expression limits")
        research = proposal.get("research")
        if not isinstance(research, dict):
            raise OptimizationError("Regular candidate research evidence is missing")
    else:
        selection, combo = proposal.get("selection"), proposal.get("combo")
        validate_super_expressions(selection, combo, operators)
        research = {key: proposal[key] for key in
                    ("hypothesis", "rationale", "failure_criterion")}
    _emit(execution_context, "optimization.proposal_validated",
          run_id=run_id, source_type=family, dataset_id=dataset_id,
          validation_status="PASS", source_fields_count=len(source_fields))
    proposal_sha256 = _digest(proposal)
    candidate_definition_sha256 = _digest({
        "source_properties_sha256": source_info["source_properties_sha256"],
        "source_type": family, "settings": settings,
        "expression": proposal.get("expression") if family == "regular" else None,
        "selection": proposal.get("selection") if family == "super" else None,
        "combo": proposal.get("combo") if family == "super" else None,
    })
    if any(row.get("candidate_definition_sha256") == candidate_definition_sha256
           for row in prior_optimization_findings):
        return {
            "status": "DUPLICATE_PROPOSAL_BLOCKED", "workflow": "optimization",
            "run_id": run_id, "source_alpha_id": alpha_id,
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "simulation_invoked": False, "alpha_submission_invoked": False,
        }
    if stop_flag is not None and stop_flag.exists():
        return {
            "status": "USER_STOPPED", "workflow": "optimization",
            "run_id": run_id, "source_alpha_id": alpha_id,
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "simulation_invoked": False, "alpha_submission_invoked": False,
        }
    branch_info = create_branch(
        state_root, source_ref=source_info["source_ref"], objective=objective,
        rationale=proposal["rationale"], changes=proposal["changes"],
        effective_settings=settings)
    branch = store.get("candidate_branch", branch_info["branch_id"])
    branch.update(proposal_sha256=proposal_sha256,
                  candidate_definition_sha256=candidate_definition_sha256,
                  research_id=active_research_id)
    _put_advanced(store, branch)
    _emit(execution_context, "optimization.candidate_branch_created",
          run_id=run_id, branch_id=branch_info["branch_id"],
          source_alpha_id=alpha_id, branch_ref=branch_info["branch_ref"])
    prereg_path = root / "state" / "research_v1_1" / "optimization" / f"{run_id}_prereg.json"
    atomic_write_json(prereg_path, {"source": source_info, "proposal": proposal,
                                    "dataset_id": dataset_id, "settings": settings,
                                    "registered_at": _now()})
    batch_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex[:8]
    branch.update(batch_id=batch_id, prereg_ref=str(prereg_path))
    _put_advanced(store, branch)
    if family == "regular":
        request = {"dataset_id": dataset_id, "label": "production",
                   "origin_alpha_id": alpha_id,
                   "variants": [{"name": "optimization_candidate",
                                 "expression": expression, "research": research}]}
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
        prepared_manifest = preparation_handoff({
            "run_id": run_id, "batch_id": batch_id,
            "request": candidate_request, "settings": settings})
        branch.update(status="awaiting_independent_authorization",
                      prereg_ref=str(prereg_path),
                      simulation_intent_ref=None)
        _put_advanced(store, branch)
        return {
            "status": "AWAITING_INDEPENDENT_AUTHORIZATION",
            "workflow": "optimization", "run_id": run_id,
            "batch_id": batch_id, "manifest": prepared_manifest,
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "simulation_invoked": False, "alpha_submission_invoked": False,
        }
    check_cache = getattr(gateway, "check_simulation_cache", None)
    if family == "regular" and callable(check_cache):
        check_cache(settings=settings, expressions=[expression])
    if stop_flag is not None and stop_flag.exists():
        branch.update(status="user_stopped", prereg_ref=str(prereg_path))
        _put_advanced(store, branch)
        return {
            "status": "USER_STOPPED", "workflow": "optimization",
            "run_id": run_id, "branch_id": branch["branch_id"],
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "simulation_invoked": False, "alpha_submission_invoked": False,
        }
    create_simulation_intent(
        intent_path, workflow="optimization", run_id=run_id,
        batch_id=batch_id, request=request, settings=settings)
    _emit(execution_context, "optimization.simulation_intent_prepared",
          run_id=run_id, batch_id=batch_id,
          simulation_intent_ref=str(intent_path), branch_id=branch["branch_id"])
    if execution_context is not None:
        bind_target = execution_context.get("bind_recovery_target")
        if callable(bind_target):
            bind_target("simulation_intent", intent_path)
    branch.update(status="simulation_prepared", prereg_ref=str(prereg_path),
                  simulation_intent_ref=str(intent_path))
    _put_advanced(store, branch)
    transition_simulation_intent(
        intent_path, expected_status="PREPARED", status="POSTING")
    _emit(execution_context, "optimization.simulation_posting",
          run_id=run_id, batch_id=batch_id,
          simulation_intent_ref=str(intent_path))
    branch.update(status="simulation_posting", simulation_invoked=True,
                  alpha_submission_invoked=False)
    _put_advanced(store, branch)
    try:
        if family == "regular":
            result = gateway.call("simulate_batch", batch_id=batch_id,
                                  label="production", dataset_id=dataset_id,
                                  origin_alpha_id=alpha_id,
                                  settings=settings, variants=request["variants"])
        else:
            result = gateway.call("simulate_super", batch_id=batch_id,
                                  settings=settings, selection=selection,
                                  combo=combo, research=research)
    except Exception:
        transition_simulation_intent(
            intent_path, expected_status="POSTING", status="OUTCOME_UNKNOWN")
        branch.update(status="outcome_unknown")
        _put_advanced(store, branch)
        _emit(execution_context, "optimization.simulation_outcome_unknown",
              run_id=run_id, batch_id=batch_id, branch_id=branch["branch_id"],
              simulation_intent_ref=str(intent_path))
        raise
    response_bytes = json.dumps(result, ensure_ascii=False, sort_keys=True,
                                default=str).encode("utf-8")
    response_path = prereg_path.with_name(f"{run_id}_response.json")
    atomic_write_json(response_path, result)
    transition_simulation_intent(
        intent_path, expected_status="POSTING", status="RESPONSE_RECEIVED",
        response_sha256=hashlib.sha256(response_bytes).hexdigest(),
        response_ref=str(response_path))
    _emit(execution_context, "optimization.simulation_response_received",
          run_id=run_id, batch_id=batch_id, response_ref=str(response_path),
          response_sha256=hashlib.sha256(response_bytes).hexdigest())
    rows = result.get("results") if isinstance(result, dict) else None
    if not valid_single_readback(rows, source_alpha_id=alpha_id):
        transition_simulation_intent(
            intent_path, expected_status="RESPONSE_RECEIVED", status="OUTCOME_UNKNOWN")
        previous = branch["updated_at"]
        branch.update(status="outcome_unknown", updated_at=_now())
        _put_advanced(store, branch)
        raise OptimizationError("candidate simulation readback is incomplete")
    readback_path = prereg_path.with_name(f"{run_id}_readback.json")
    atomic_write_json(readback_path, rows[0])
    transition_simulation_intent(
        intent_path, expected_status="RESPONSE_RECEIVED", status="READ_BACK",
        receipt_ref=str(readback_path))
    _emit(execution_context, "optimization.simulation_readback_completed",
          run_id=run_id, batch_id=batch_id,
          candidate_alpha_id=rows[0]["alpha_id"],
          readback_ref=str(readback_path))
    # Re-read the source definition after simulation. Performance metrics may
    # change independently, so compare only identity, family, settings and code.
    latest_source = gateway.call("get_alpha_details", alpha_id=alpha_id)
    if (not isinstance(latest_source, dict) or
            _source_properties_digest(latest_source) !=
            source_info["source_properties_sha256"]):
        branch.update(status="source_integrity_unresolved",
                      receipt_ref=str(readback_path),
                      simulation_intent_ref=str(intent_path),
                      candidate_alpha_id=rows[0]["alpha_id"],
                      unresolved=["source_alpha_definition_changed_or_unreadable"])
        _put_advanced(store, branch)
        raise OptimizationError(
            "source Alpha definition could not be verified unchanged after simulation")
    _emit(execution_context, "optimization.source_integrity_verified",
          run_id=run_id, source_alpha_id=alpha_id,
          source_properties_sha256=source_info["source_properties_sha256"])
    audit_path = prereg_path.with_name(f"{run_id}_audit.json")
    audit = record_pending_audit(
        rows[0]["details"], workflow="optimization", source=details)
    audit["source_properties_sha256"] = source_info["source_properties_sha256"]
    audit["source_snapshot_sha256"] = source_info["details_sha256"]
    atomic_write_json(audit_path, audit)
    report_path = prereg_path.with_name(f"{run_id}_optimization_report.json")
    report = {
        "schema_version": 1, "workflow": "optimization",
        "source_alpha_id": alpha_id, "source_type": family,
        "source_ref": source_info["source_ref"],
        "source_snapshot_ref": source_info["snapshot_ref"],
        "source_snapshot_sha256": source_info["details_sha256"],
        "source_properties_sha256": source_info["source_properties_sha256"],
        "candidate_branch_id": branch["branch_id"],
        "research_id": active_research_id,
        "proposal_sha256": proposal_sha256,
        "candidate_definition_sha256": candidate_definition_sha256,
        "candidate_alpha_id": rows[0]["alpha_id"],
        "objective": objective, "hypothesis": proposal["hypothesis"],
        "rationale": proposal["rationale"], "changes": proposal["changes"],
        "effective_settings": settings, "dataset_id": dataset_id,
        "simulation_intent_ref": str(intent_path),
        "readback_ref": str(readback_path), "audit_ref": str(audit_path),
        "source_unchanged_verified": True,
        "candidate_status": "simulated_pending_audit",
        "pending": audit["pending"], "created_at": _now()}
    atomic_write_json(report_path, report)
    qualification = CandidateQualificationService(
        gateway, state_root, config).qualify_live(
            workflow="optimization", alpha_id=rows[0]["alpha_id"],
            candidate_ref=branch["branch_id"], source_ref=str(report_path),
            evidence_refs={"source_snapshot": source_info["snapshot_ref"],
                           "simulation_intent": str(intent_path),
                           "readback": str(readback_path), "audit": str(audit_path),
                           "optimization_report": str(report_path)},
            fallback_details=rows[0].get("details"))
    candidate_record = store.get("candidate", qualification["candidate_id"])
    policy_sha256 = candidate_record.get("policy_sha256")
    report["candidate_id"] = qualification["candidate_id"]
    report["candidate_status"] = qualification["candidate_status"]
    report["preferred_status"] = qualification["preferred"]["status"]
    report["candidate_record_ref"] = qualification["candidate_ref"]
    report["preferred_record_ref"] = qualification["preferred_ref"]
    _emit(execution_context, "optimization.qualification_completed",
          run_id=run_id, source_alpha_id=alpha_id,
          candidate_alpha_id=rows[0]["alpha_id"],
          candidate_id=qualification["candidate_id"],
          candidate_status=qualification["candidate_status"],
          preferred_status=qualification["preferred"]["status"],
          candidate_ref=qualification["candidate_ref"],
          preferred_ref=qualification["preferred_ref"])
    atomic_write_json(report_path, report)
    branch.update(status="candidate_evaluated", receipt_ref=str(readback_path),
                  simulation_intent_ref=str(intent_path), response_ref=str(response_path),
                  audit_ref=str(audit_path), runner=result.get("runner"),
                  report_ref=str(report_path), candidate_alpha_id=rows[0]["alpha_id"],
                  candidate_id=qualification["candidate_id"],
                  candidate_status=qualification["candidate_status"],
                  preferred_status=qualification["preferred"]["status"],
                  policy_sha256=policy_sha256,
                  candidate_record_ref=qualification["candidate_ref"],
                  preferred_record_ref=qualification["preferred_ref"],
                  budget={"limits": {"experiments": 1},
                          "reserved": {"experiments": 0},
                          "used": {"experiments": 1}},
                  source_unchanged_verified=True)
    _put_advanced(store, branch)
    return {"branch_id": branch["branch_id"], "branch_ref": branch_info["branch_ref"],
            "source_alpha_id": alpha_id, "candidate_alpha_id": rows[0]["alpha_id"],
            "candidate_id": qualification["candidate_id"],
            "candidate_status": qualification["candidate_status"],
            "preferred_status": qualification["preferred"]["status"],
            "policy_sha256": policy_sha256,
            "candidate_ref": qualification["candidate_ref"],
            "preferred_ref": qualification["preferred_ref"],
            "batch_id": batch_id, "prereg_ref": str(prereg_path),
            "simulation_intent_ref": str(intent_path),
            "response_ref": str(response_path),
            "receipt_ref": str(readback_path), "readback_ref": str(readback_path),
            "audit_ref": str(audit_path),
            "report_ref": str(report_path), "source_unchanged_verified": True,
            "simulation_invoked": True, "alpha_submission_invoked": False,
            "proposal_sha256": proposal_sha256,
            "candidate_definition_sha256": candidate_definition_sha256,
            "status": branch["status"]}

