"""Read-only execution trace projection across Task, domain and model evidence."""

from alpha_research.orchestration.evidence.trace_records import (_collect_values, _collect_references, _read_object, _evidence_manifest, _safe_model_call, _model_budget_trace,
)
from alpha_research.orchestration.evidence.domain_trace import collect_domain_trace
import hashlib
import re
from pathlib import Path

from alpha_research.orchestration.evidence.journal import ExecutionEventJournal
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.state.records import ResearchRecordStore
















def inspect_execution_trace(state_root, task_id):
    """Verify the Task event chain and correlate existing model/domain records."""
    root = Path(state_root).resolve()
    runner = ControlTaskService(root)
    task = runner.load(task_id)
    workspace = runner.bindings.workspace_for((task)["task_id"])
    journal = ExecutionEventJournal(root, task_id)
    events = journal.read_events()
    verification = journal.verify()
    trace_meta = task.get("trace")
    trace_ref = trace_meta.get("journal_ref") if isinstance(trace_meta, dict) else None
    trace_binding_valid = trace_ref == str(journal.path)
    trace_events_consistent = len(events) == verification["event_count"]
    research_id = (task.get("research_identity") or {}).get("research_id")
    event_research_ids = []
    domain_run_ids = {"super": set(), "optimization": set()}
    for event in events:
        if not isinstance(event, dict):
            continue
        top_level_id = event.get("research_id")
        payload = event.get("payload")
        payload_id = payload.get("research_id") if isinstance(payload, dict) else None
        event_type = event.get("event_type")
        domain_run_id = payload.get("run_id") if isinstance(payload, dict) else None
        if (isinstance(domain_run_id, str) and isinstance(event_type, str) and event_type.startswith("super.")):
            domain_run_ids["super"].add(domain_run_id)
            event_research_ids.append("super:" + domain_run_id)
        elif (isinstance(domain_run_id, str) and isinstance(event_type, str)
              and event_type.startswith("optimization.")):
            domain_run_ids["optimization"].add(domain_run_id)
            event_research_ids.append("optimization:" + domain_run_id)
        else:
            event_research_ids.extend(
                value for value in (top_level_id, payload_id)
                if isinstance(value, str))
    research_ids = list(dict.fromkeys(
        [value for value in [research_id] if isinstance(value, str)]
        + event_research_ids))

    calls = []
    calls_root = workspace / "state" / "logs" / "model_calls"
    if calls_root.exists() and research_ids:
        for path in sorted(calls_root.glob("*.record.json")):
            record = _read_object(path, root=workspace)
            if record and record.get("research_id") in set(research_ids):
                calls.append(_safe_model_call(path, record))

    model_budgets = [
        _model_budget_trace(workspace, current_id, any(
            row.get("research_id") == current_id for row in calls),)
        for current_id in research_ids
    ]
    model_budget = next(
        (row for row in model_budgets if row["research_id"] == research_id),
        model_budgets[0] if model_budgets else None,)
    for budget_row in model_budgets:
        if budget_row.get("status") != "VERIFIED":
            continue
        expected_ids = {row.get("call_id") for row in budget_row.get("calls", [])
                        if isinstance(row.get("call_id"), str)}
        actual_ids = {row.get("call_id") for row in calls
                      if row.get("research_id") == budget_row["research_id"]
                      and isinstance(row.get("call_id"), str)}
        missing_ids = sorted(expected_ids - actual_ids)
        budget_row["model_record_coverage"] = {
            "status": "COMPLETE" if not missing_ids else "PARTIAL",
            "expected_call_count": len(expected_ids),
            "recorded_call_count": len(expected_ids & actual_ids),
            "missing_call_ids": missing_ids,
        }
    session_ids = sorted({row.get("session_id") for row in calls
                          if isinstance(row.get("session_id"), str)})
    sessions = []
    for session_id in session_ids:
        path = workspace / "state" / "logs" / "model_sessions" / f"{session_id}.json"
        index = _read_object(path, root=workspace)
        raw_call_ids = index.get("call_ids") if index else None
        expected_calls = set(raw_call_ids) if isinstance(raw_call_ids, list) else set()
        actual_calls = {row.get("call_id") for row in calls
                        if row.get("session_id") == session_id}
        sessions.append({
            "session_id": session_id,
            "status": "READABLE" if index else "MISSING_OR_UNREADABLE",
            "index_ref": str(path),
            "call_ids": sorted(expected_calls) if index else [],
            "missing_call_ids": sorted(expected_calls - actual_calls),
            "unindexed_call_ids": sorted(actual_calls - expected_calls),
            "batches": index.get("batches", []) if index else [],
        })

    (domain) = collect_domain_trace(
        domain_run_ids=domain_run_ids,
        events=events,
        research_id=research_id,
        research_ids=research_ids,
        root=workspace,)

    candidate_ids = set()
    for event in events:
        candidate_ids.update(_collect_values(event.get("payload") or {}, "candidate_id"))
    if (domain.get("super_run") or {}).get("candidate_id"):
        candidate_ids.add((domain.get("super_run") or {})["candidate_id"])
    for super_run in domain.get("super_runs", []):
        candidate_id = super_run.get("candidate_id")
        if isinstance(candidate_id, str):
            candidate_ids.add(candidate_id)
    for optimization in domain.get("optimization_runs", []):
        candidate_id = (optimization.get("report") or {}).get("candidate_id")
        if isinstance(candidate_id, str):
            candidate_ids.add(candidate_id)
    candidate_ids = {value for value in candidate_ids
                     if re.fullmatch(r"[0-9a-f]{32}", value)}
    try:
        store = ResearchRecordStore(workspace)
        candidate_rows, preferred_rows = [], []
        for candidate_id in sorted(candidate_ids):
            try:
                candidate = store.get("candidate", candidate_id)
                if candidate:
                    candidate_rows.append(candidate)
            except (KeyError, FileNotFoundError):
                pass
            try:
                preferred = store.get("preferred", candidate_id)
                if preferred:
                    preferred_rows.append(preferred)
            except (KeyError, FileNotFoundError):
                pass
        def qualification_summary(row):
            return {key: row.get(key) for key in (
                "candidate_id", "alpha_id", "workflow", "status",
                "candidate_status", "preferred_status", "metrics",
                "failures", "pending", "source_ref", "candidate_ref",
                "evidence_refs", "created_at", "updated_at",) if key in row}
        domain["qualification_records"] = {
            "status": "READABLE",
            "candidates": [qualification_summary(row) for row in candidate_rows],
            "preferred": [qualification_summary(row) for row in preferred_rows],
        }
    except (OSError, ValueError, KeyError, TypeError):
        domain["qualification_records"]["status"] = "UNREADABLE"

    intent_refs = set()
    intent_context = {}
    for event in events:
        payload = event.get("payload") or {}
        event_type = event.get("event_type", "")
        inferred_workflow = (event_type.split(".", 1)[0]
                             if event_type.startswith(("regular.", "super.", "optimization."))
                             else None)
        for key, value in payload.items():
            if key.endswith("_ref") and isinstance(value, str):
                intent_refs.add(value)
                if "intent" in key and inferred_workflow in {"regular", "super", "optimization",}:
                    intent_context[value] = {
                        "workflow": inferred_workflow,
                        "batch_ref": payload.get("batch_ref"),
                        "probe_batch": payload.get("probe_batch"),
                    }
    if domain.get("campaign"):
        for row in domain["campaign"].get("batch_intents", []):
            intent_ref = row.get("intent_ref")
            if isinstance(intent_ref, str):
                intent_refs.add(intent_ref)
                intent_context.setdefault(intent_ref, {
                    "workflow": "regular", "batch_ref": row.get("batch_ref")},)
    recovery_target = task.get("recovery_target") or {}
    if recovery_target.get("kind") == "simulation_intent":
        intent_refs.add(recovery_target.get("ref"))
    for ref in sorted(value for value in intent_refs if value):
        path = Path(ref)
        if not path.is_absolute():
            path = root / path
        try:
            if path.is_symlink():
                continue
            path = path.resolve(strict=True)
            if not path.is_relative_to(root):
                continue
        except (OSError, RuntimeError):
            continue
        intent = _read_object(path, root=root)
        inferred = intent_context.get(ref, {})
        workflow = (intent.get("workflow") if intent else None) or inferred.get("workflow")
        if intent and workflow in ("regular", "super", "optimization"):
            body = {
                "workflow": workflow,
                "batch_ref": inferred.get("batch_ref"),
                "probe_batch": inferred.get("probe_batch"),
                "status": intent.get("status"),
                "run_id": intent.get("run_id"),
                "batch_id": intent.get("batch_id"),
                "response_sha256": intent.get("response_sha256"),
                "response_ref": intent.get("response_ref"),
                "receipt_ref": intent.get("receipt_ref"),
                "intent_ref": str(path),
            }
            body["intent_sha256"] = hashlib.sha256(
                path.read_bytes()).hexdigest()
            domain["simulation_intents"].append(body)

    evidence_refs = {
        str(root / "state" / "research_v1_1" / "orchestration" /
            f"{task_id}.json")
    }
    if isinstance(trace_ref, str):
        evidence_refs.add(trace_ref)
    for event in events:
        evidence_refs.update(_collect_references(event.get("payload") or {}))
    for budget_row in model_budgets:
        if budget_row.get("ledger_ref") and Path(budget_row["ledger_ref"]).is_file():
            evidence_refs.add(budget_row["ledger_ref"])
    for row in calls:
        evidence_refs.update(row.get(key) for key in (
            "context_ref", "response_ref", "record_ref",
            "knowledge_pack_ref", "batch_ref",) if isinstance(row.get(key), str))
    for row in sessions:
        evidence_refs.add(row["index_ref"])
    if domain.get("campaign"):
        evidence_refs.add(domain["campaign"]["campaign_state_ref"])
        evidence_refs.add(domain["campaign"]["campaign_summary_ref"])
        for row in domain["campaign"].get("batch_intents", []):
            evidence_refs.update(row.get(key) for key in ("batch_ref", "intent_ref")
                                 if isinstance(row.get(key), str))
        for row in domain["campaign"].get("dataset_reviews", {}).values():
            if isinstance(row.get("review_ref"), str):
                evidence_refs.add(row["review_ref"])
    if domain.get("super_run"):
        evidence_refs.update(value for key, value in
                             domain["super_run"].items()
                             if key.endswith("_ref") and isinstance(value, str))
    for optimization in domain.get("optimization_runs", []):
        if isinstance(optimization.get("report_ref"), str):
            evidence_refs.add(optimization["report_ref"])
        for group in ("report", "branch", "source"):
            evidence_refs.update(
                value for key, value in (optimization.get(group) or {}).items()
                if key.endswith("_ref") and isinstance(value, str))
    target_ref = (task.get("recovery_target") or {}).get("ref")
    if isinstance(target_ref, str):
        evidence_refs.add(target_ref)
    evidence_manifest = _evidence_manifest(root, evidence_refs)

    return {
        "schema_version": 1,
        "status": ("TRACE_VERIFIED" if verification["status"] == "VERIFIED"
                   and verification["event_count"] > 0
                   and trace_binding_valid and trace_events_consistent
                   else "TRACE_INCOMPLETE"),
        "trace_binding_valid": trace_binding_valid,
        "trace_events_consistent": trace_events_consistent,
        "task": {
            "task_id": task_id, "workflow": task.get("workflow"),
            "status": task.get("status"), "steps": task.get("steps"),
            "budget": task.get("budget"), "request_sha256": task.get("request_sha256"),
            "research_id": research_id,
            "execution_workspace": str(workspace),
            "research_ids": research_ids,
            "recovery_target": task.get("recovery_target"),
            "trace_ref": trace_ref,
            "checkpoint_names": sorted(task.get("checkpoints", {})),
        },
        "journal_verification": verification,
        "events": events,
        "model_calls": calls,
        "model_budget": model_budget,
        "model_budgets": model_budgets,
        "model_sessions": sessions,
        "evidence_manifest": evidence_manifest,
        "domain_evidence": domain,
    }
