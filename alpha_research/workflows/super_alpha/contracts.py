"""Shared event and historical-feedback contracts for Super research."""
from alpha_research.expressions.super_alpha import SuperScopeError


def _emit(execution_context, event_type, **payload):
    callback = (execution_context or {}).get("emit_event")
    if isinstance(payload.get("run_id"), str):
        payload.setdefault("research_id", "super:" + payload["run_id"])
    if callable(callback):
        callback(event_type, payload)


def _prior_super_findings(store, region, objective, *, exclude_run_id=None, limit=5):
    """Return bounded, same-region/objective Super outcomes as planning context."""
    if type(limit) is not int or limit < 1:
        raise SuperScopeError("Super feedback limit must be positive")
    rows = [row for row in store.list("super_run")
            if row.get("run_id") != exclude_run_id
            and row.get("region") == region and row.get("objective") == objective]
    rows.sort(key=lambda row: row.get("updated_at", ""), reverse=True)
    findings = []
    for row in rows[:limit]:
        candidate = {}
        if isinstance(row.get("candidate_id"), str):
            try:
                candidate = store.get("candidate", row["candidate_id"])
            except (FileNotFoundError, ValueError):
                candidate = {}
        findings.append({
            "run_id": row["run_id"],
            "status": row.get("status"),
            "candidate_alpha_id": row.get("candidate_alpha_id"),
            "candidate_status": row.get("candidate_status"),
            "preferred_status": row.get("preferred_status"),
            "proposal_sha256": row.get("proposal_sha256"),
            "candidate_definition_sha256": row.get("candidate_definition_sha256"),
            "failures": candidate.get("failures", []),
            "pending": candidate.get("pending", []),
            "metrics": candidate.get("metrics", {}),
            "audit_ref": row.get("audit_ref"),
            "readback_ref": row.get("readback_ref"),
        })
    return findings


