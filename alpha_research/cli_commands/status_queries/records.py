"""Read-only projections of candidate, preferred and optimization evidence."""
import json
from alpha_research.cli_commands.status_queries.record_details import (
    read_optimization_snapshot, metric_snapshot, build_record_extra,
)


def read_optimization_snapshot(root, snapshot_ref):
    if not isinstance(snapshot_ref, str) or not snapshot_ref:
        return {}
    try:
        snapshot_path = Path(snapshot_ref)
        state_dir = root / "state"
        research_dir = state_dir / "research_v1_1"
        optimization_dir = research_dir / "optimization"
        snapshot_dir = optimization_dir / "snapshots"
        if any(path.is_symlink() for path in
               (state_dir, research_dir, optimization_dir, snapshot_dir)):
            return {}
        snapshot_root = snapshot_dir.resolve(strict=True)
        resolved = snapshot_path.resolve(strict=True)
        if (snapshot_path.is_symlink() or not resolved.is_relative_to(snapshot_root)
                or not resolved.is_relative_to(root.resolve())
                or not resolved.is_file() or resolved.stat().st_size > 5 * 1024 * 1024):
            return {}
        value = json.loads(resolved.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError, RuntimeError):
        return {}


def metric_snapshot(details):
    block = details.get("is") if isinstance(details.get("is"), dict) else {}
    keys = ("sharpe", "fitness", "turnover", "returns", "drawdown", "margin", "weight")
    return {key: block[key] for key in keys
            if isinstance(block.get(key), (int, float))
            and not isinstance(block[key], bool)}


def record_summaries(root, current_policy, kind, limit=200):
    storage_kind = {"candidate_evaluations": "candidate",
                    "preferred_evaluations": "preferred"}.get(kind, kind)
    state_dir = root / "state"
    research_dir = state_dir / "research_v1_1"
    folder = research_dir / storage_kind
    output = []
    if (not any(path.is_symlink() for path in (state_dir, research_dir, folder))
            and folder.is_dir()):
        for record_path in sorted(folder.glob("*.json")):
            try:
                if (record_path.is_symlink() or not record_path.is_file()
                        or record_path.stat().st_size > 1024 * 1024):
                    continue
                item = json.loads(record_path.read_text(encoding="utf-8"))
                if not isinstance(item, dict):
                    raise ValueError("research record must be a JSON object")
                if kind != "candidate_evaluations" and storage_kind == "candidate" and item.get("status") != "CANDIDATE":
                    continue
                if kind != "preferred_evaluations" and storage_kind == "preferred" and item.get("status") != "PREFERRED":
                    continue
                policy_sha = item.get("policy_sha256")
                policy_current = (
                    current_policy == policy_sha
                    if isinstance(policy_sha, str) else None)
                candidate_status = item.get("candidate_status") or (
                    item.get("status") if storage_kind == "candidate" else None)
                preferred_status = item.get("preferred_status") or (
                    item.get("status") if storage_kind == "preferred" else None)
                if (storage_kind in {"candidate", "candidate_branch", "super_run"}
                        and candidate_status == "CANDIDATE"):
                    if policy_current is False:
                        candidate_status = "POLICY_STALE"
                        preferred_status = "NOT_CANDIDATE"
                    elif policy_current is None:
                        candidate_status = "POLICY_UNBOUND"
                        preferred_status = "NOT_CANDIDATE"
                if storage_kind == "preferred" and item.get("status") == "PREFERRED":
                    if policy_current is False:
                        preferred_status = "NOT_CANDIDATE"
                    elif policy_current is None:
                        preferred_status = "POLICY_UNBOUND"
                extra = build_record_extra(root, item, storage_kind, kind)
                output.append({
                    "id": item.get("candidate_id") or item.get("run_id") or item.get("branch_id") or
                          item.get("source_id"),
                    "run_id": item.get("run_id"),
                    "branch_id": item.get("branch_id"),
                    "candidate_id": item.get("candidate_id"),
                    "alpha_id": item.get("alpha_id"),
                    "evidence_origin": item.get("evidence_origin"),
                    "source_alpha_id": item.get("source_alpha_id") or item.get("alpha_id"),
                    "workflow": item.get("workflow"),
                    "region": item.get("region"),
                    "objective": item.get("objective"),
                    "requested_delay": item.get("requested_delay"),
                    "allowed_delays": item.get("allowed_delays", []),
                    **extra,
                    "candidate_status": candidate_status,
                    "preferred_status": preferred_status,
                    "policy_current": policy_current,
                    "policy_sha256": policy_sha,
                    "candidate_alpha_id": item.get("candidate_alpha_id"),
                    "status": item.get("status"),
                    "simulation_intent_ref": item.get("simulation_intent_ref"),
                    "response_ref": item.get("response_ref"),
                    "receipt_ref": item.get("receipt_ref") or item.get("readback_ref"),
                    "audit_ref": item.get("audit_ref"),
                    "report_ref": item.get("report_ref"),
                    "prereg_ref": item.get("prereg_ref") or extra.get("prereg_ref"),
                    "manifest_ref": item.get("manifest_ref"),
                    "batch_id": item.get("batch_id") or extra.get("batch_id"),
                    "iteration_session_id": item.get("iteration_session_id"),
                    "iterations_completed": item.get("iterations_completed"),
                    "iteration_budget": item.get("iteration_budget"),
                    "iteration_stop_reason": item.get("iteration_stop_reason"),
                    "iteration_ref": item.get("iteration_ref"),
                    "proposal_sha256": item.get("proposal_sha256"),
                    "candidate_definition_sha256": item.get("candidate_definition_sha256"),
                    "eligible_alpha_count": (item.get("eligible_alpha_count")
                        if item.get("eligible_alpha_count") is not None
                        else extra.get("eligible_alpha_count")),
                    "unresolved_count": (item.get("unresolved_count")
                        if item.get("unresolved_count") is not None
                        else extra.get("unresolved_count")),
                    "unresolved": (item.get("unresolved")
                        if isinstance(item.get("unresolved"), list)
                        else extra.get("unresolved")),
                    "ra_fail_count": (item.get("gate_evidence") or {}).get("ra_fail_count")
                        if isinstance(item.get("gate_evidence"), dict)
                        else item.get("ra_fail_count"),
                    "failures": item.get("failures", []),
                    "pending": item.get("pending", []),
                    "metrics": item.get("metrics", {}),
                    "correlations": item.get("correlations", {}),
                    "gate_evidence": item.get("gate_evidence", {}),
                    "thresholds": item.get("thresholds", {}),
                    "qualified": item.get("qualified"),
                    "evidence_refs": item.get("evidence_refs", {}),
                    "evidence_sha256": item.get("evidence_sha256"),
                    "policy_sha256": item.get("policy_sha256"),
                    "source_ref": item.get("source_ref"),
                    "candidate_ref": item.get("candidate_ref"),
                    "preferred_ref": item.get("preferred_ref"),
                    "created_at": item.get("created_at"),
                    "updated_at": item.get("updated_at"),
                    "simulation_invoked": item.get("simulation_invoked"),
                    "alpha_submission_invoked": item.get("alpha_submission_invoked"),
                    "source_unchanged_verified": item.get("source_unchanged_verified"),
                    "path": str(record_path)})
            except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
                output.append({"path": str(record_path), "status": "unreadable"})
    output.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
    return output if limit is None else output[:limit]
