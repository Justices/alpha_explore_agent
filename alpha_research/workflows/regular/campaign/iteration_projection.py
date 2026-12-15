"""Durable Campaign state, checkpoints and iteration ledger synchronization."""
from pathlib import Path
from alpha_research.workflows.iteration import _hash as _iteration_hash
from alpha_research.state.store import (
    read_json,
)


def sync_campaign_iterations(state, ledger):
    """Idempotently mirror durable Campaign attempts into the shared iteration ledger."""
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
