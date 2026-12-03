"""Application service for the local, read-only status projection."""
import json

from alpha_research.config import DEFAULT_CONFIG
from alpha_research.state.paths import CATALOG_SNAPSHOT_ROOT
from alpha_research.application.queries.research.campaigns import collect_campaign_state
from alpha_research.application.queries.research.records import record_summaries


def build_status_report(args, root, stop_flag, *, candidate_pool_type,
                        record_store_type, policy_hash_fn,
                        campaign_can_resume_fn):
    config_path = args.config or root / "config" / "nastu_quant.json"
    config_status = "loaded"
    # Gate and Preferred policies are application-owned. Scope-only config
    # edits must not make existing assessments appear stale or redefine the
    # thresholds displayed by the workbench.
    current_policy = policy_hash_fn(DEFAULT_CONFIG)
    try:
        pool_config = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(pool_config, dict):
            raise ValueError("configuration must be an object")
    except FileNotFoundError:
        config_status = "missing"
    except (OSError, ValueError, TypeError):
        config_status = "unreadable"
    qualification_policy = {
        "status": "available",
        "version": "preferred-v1",
        "candidate": DEFAULT_CONFIG["gate"],
        "preferred": DEFAULT_CONFIG["preferred"],
        "policy_sha256": current_policy,
    }
    unfinished, campaigns, v11_campaigns = collect_campaign_state(
        root, campaign_can_resume_fn)

    try:
        if current_policy is None:
            raise ValueError("current admission policy is unavailable")
        global_pool = candidate_pool_type(record_store_type(root)).build_index(
            current_policy_sha256=current_policy)
        global_pool = {**global_pool, "status": "available"}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        global_pool = {"status": "unavailable", "reason": type(exc).__name__}
    # Keep the history bounded without dropping the current evaluation of an
    # older Alpha that remains in the authoritative pool.
    candidate_evaluations = record_summaries(root, current_policy, "candidate_evaluations", limit=None)
    current_candidate_ids = {row["candidate_id"] for row in global_pool.get("entries", [])}
    current_candidate_evaluations = [row for row in candidate_evaluations
                                     if row.get("candidate_id") in current_candidate_ids
                                     and row.get("evidence_origin") != "OFFLINE_DOMAIN_MOCK"]
    return {"global_alpha_pool": global_pool,
                      "qualification_policy": qualification_policy,
                      "research_config": {"status": config_status, "path": str(config_path)},
                      "catalog_snapshot_root": str(CATALOG_SNAPSHOT_ROOT),
                      "stopped": stop_flag.exists(),
                      "unfinished_batches": unfinished,
                      "campaigns": campaigns,
                      "v11_campaigns": v11_campaigns,
                      "v11_super_runs": record_summaries(root, current_policy, "super_run"),
                      "v11_optimization_sources": record_summaries(root, current_policy, "optimization_source"),
                      "v11_candidate_branches": record_summaries(root, current_policy, "candidate_branch"),
                      "v11_candidates": [
                          row for row in global_pool.get("entries", [])
                          if row["candidate_status"] == "CANDIDATE"],
                      "v11_preferred": [
                          row for row in global_pool.get("entries", [])
                          if row["candidate_status"] == "CANDIDATE" and
                             row["preferred_status"] == "PREFERRED"],
                      "v11_current_candidate_evaluations": current_candidate_evaluations,
                      "v11_candidate_evaluations": candidate_evaluations[:200],
                      "v11_preferred_evaluations": record_summaries(root, current_policy, "preferred_evaluations")}
