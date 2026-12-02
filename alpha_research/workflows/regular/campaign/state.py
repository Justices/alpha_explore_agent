"""Durable Campaign state, checkpoints and iteration ledger synchronization."""
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from alpha_research.workflows.iteration import IterationLedger, _hash as _iteration_hash
from alpha_research.state.store import (
    atomic_write_json, has_only_completed_probes, is_pre_submission_draft, read_json,
)
from alpha_research.state.records import ResearchRecordStore
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.campaign.contracts import _now, _key, _subtask_summary


def _persist_record(store, kind, record):
    """Upsert a versioned record without timestamp regressions."""
    identity = {
        "campaign": "campaign_id",
        "dataset_subtask": "subtask_id",
        "combination": "combination_id",
    }[kind]
    try:
        previous = store.get(kind, record[identity])
    except FileNotFoundError:
        previous = None
    if previous is not None and {key: value for key, value in previous.items()
                                 if key not in {"created_at", "updated_at"}} == record:
        return
    now = datetime.now(timezone.utc)
    if previous is not None:
        last = datetime.fromisoformat(previous["updated_at"])
        if now <= last:
            now = last + timedelta(microseconds=1)
        record["created_at"] = previous["created_at"]
    else:
        record["created_at"] = now.isoformat()
    record["updated_at"] = now.isoformat()
    return store.put(
        kind, record,
        expected_updated_at=previous["updated_at"] if previous else None)


def _checkpoint_campaign(state, state_root, path):
    """Commit the Campaign before updating its derived records."""
    store = ResearchRecordStore(state_root)
    summaries = _subtask_summary(state)
    completed = {entry["item_index"] for entry in state["completed"]}
    subtask_ids = []
    records = []
    for summary in summaries:
        subtask_id = _key({"campaign_id": state["campaign_id"],
                           "dataset_id": summary["dataset_id"]})
        subtask_ids.append(subtask_id)
        summary["subtask_id"] = subtask_id
        combination_ids = []
        for index, item in enumerate(state["items"]):
            if item["dataset_id"] != summary["dataset_id"]:
                continue
            combination_id = _key({
                "subtask_id": subtask_id,
                "region": item["region"],
                "delay": item["delay"], "universe": item["universe"]})
            combination_ids.append(combination_id)
            combination = summary["combinations"][len(combination_ids) - 1]
            combination["combination_id"] = combination_id
            support_ref = state["plan_evidence_ref"]
            effective = {
                "dataset_id": item["dataset_id"], "region": item["region"],
                "delay": item["delay"], "universe": item["universe"],
                "category": item["category"]}
            receipts = [
                entry for entry in state["completed"]
                if entry["item_index"] == index]
            records.append(("combination", {
                "schema_version": 1, "combination_id": combination_id,
                "subtask_id": subtask_id, "effective_settings": effective,
                "support_evidence_ref": support_ref, "status": combination["status"],
                "failure_history": combination["failure_history"],
                "batch_refs": [entry["batch_dir"] for entry in receipts],
                "candidate_statuses": [
                    entry["candidate_status"] for entry in receipts],
                "completed_batches": len(receipts)}))
        summary["combination_ids"] = combination_ids
        records.append(("dataset_subtask", {
            "schema_version": 1, "subtask_id": subtask_id,
            "campaign_id": state["campaign_id"],
            "dataset_id": summary["dataset_id"],
            "combination_ids": combination_ids,
            "combinations": summary["combinations"],
            "completed_batches": summary["completed_batches"],
            "status": summary["status"]}))
    state["subtasks"] = summaries
    request = state["request"]
    records.append(("campaign", {
        "schema_version": 2, "campaign_id": state["campaign_id"],
        "workflow": "regular",
        "request": {
            "objective": request["objective"], "region": request["region"],
            "dataset_ids": request["dataset_ids"],
            "category": request["category"], "delay": request["delay"],
            "universe": request["universe"],
            "profile": "ppa" if request["ppa_profile"] else "regular"},
        "scope_revision": 1,
        "budget": state["budget"],
        "dataset_subtask_ids": subtask_ids,
        "plan_evidence_ref": state["plan_evidence_ref"],
        "status": state["status"],
        "stop_reason": state.get("error") or (
            state["status"] if state["status"] in
            ("budget_complete", "scope_complete", "partial", "user_stopped", "unresolved") else None),
        "coverage": {
            "eligible_combinations": len(state["items"]),
            "completed_combinations": len(completed),
            "unexamined_combinations": len(state["items"]) - len(completed),
            "unselected_dataset_ids":
                state["plan"].get("unselected_dataset_ids", []),
            "unresolved": state["plan"].get("unresolved", [])}}))
    state["updated_at"] = _now()
    atomic_write_json(path, state)
    failed_records = 0
    for kind, record in records:
        try:
            _persist_record(store, kind, record)
        except (OSError, ValueError):
            failed_records += 1
    if failed_records:
        write_progress(f"Campaign 已保存，{failed_records} 条派生记录待同步")


def _sync_iteration_ledger(state, ledger):
    """Idempotently mirror durable Campaign attempts into the shared P9 ledger."""
    attempts = []
    for receipt in state.get("completed", []):
        batch_ref = receipt.get("batch_dir")
        if not isinstance(batch_ref, str) or not batch_ref:
            continue
        batch = Path(batch_ref)
        result = read_json(batch / "results.json", default={})
        prereg = read_json(batch / "prereg.json", default={})
        context = read_json(batch / "batch_context.json", default={})
        proposal = prereg.get("proposal")
        variants = prereg.get("variants")
        proposal_sha = (_iteration_hash(proposal)
                        if isinstance(proposal, dict) else None)
        definition_sha = (_iteration_hash([
            row.get("expression") for row in variants if isinstance(row, dict)])
            if isinstance(variants, list) else None)
        gate_rows = [row for row in (result.get("gate") or {}).values()
                     if isinstance(row, dict)]
        candidate_status = (
            "CANDIDATE" if any(row.get("status") == "CANDIDATE"
                               for row in gate_rows) else
            next((row.get("status") for row in gate_rows), None))
        completed_at = (receipt.get("completed_at") or receipt.get("finished_at")
                        or context.get("completed_at") or context.get("started_at")
                        or "completion-time-unavailable")
        started_at = (context.get("started_at") or receipt.get("started_at")
                      or completed_at)
        attempts.append((completed_at, {
            "round_key": batch_ref, "status": "COMPLETED",
            "candidate_status": candidate_status,
            "alpha_ids": receipt.get("alpha_ids", []),
            "proposal_sha256": proposal_sha,
            "definition_sha256": definition_sha,
            "evidence_refs": {
                "batch": batch_ref, "results": str(batch / "results.json"),
                "preregistration": str(batch / "prereg.json")},
            "started_at": started_at,
            "completed_at": completed_at,
        }))
    for failure in state.get("failures", []):
        attempt = failure.get("attempt")
        if type(attempt) is not int:
            continue
        reason = failure.get("reason") or "unresolved_attempt"
        evidence_refs = ({"batch": str(failure["batch_ref"])}
                         if isinstance(failure.get("batch_ref"), (str, Path)) else {})
        recorded_at = (failure.get("recorded_at") or failure.get("completed_at")
                       or failure.get("started_at")
                       or f"failure-time-unavailable:{failure.get('item_index')}:{attempt}")
        attempts.append((recorded_at, {
            "round_key": f"failure:{failure.get('item_index')}:{attempt}",
            "status": "FAILED", "reason": str(reason)[:300],
            "failure_signature_sha256": _iteration_hash({"reason": reason}),
            "evidence_refs": evidence_refs,
            "started_at": failure.get("started_at") or recorded_at,
            "completed_at": recorded_at,
        }))
    for _, entry in sorted(attempts, key=lambda value: value[0]):
        ledger.record_round(**entry)
