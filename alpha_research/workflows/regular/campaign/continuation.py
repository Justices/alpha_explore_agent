"""Explicit continuation policy, separate from immutable scope and POST evidence."""
from alpha_research.agents.governance import UNSETTLED_CALL_REASON
from alpha_research.workflows.regular.campaign.aggregate import RegularCampaign
from alpha_research.workflows.regular.campaign.contracts import _now
from alpha_research.workflows.regular.campaign_report import current_campaign_findings


def enable_continuation(state):
    if state.get("continuous") is True:
        RegularCampaign(state)
        return
    campaign = RegularCampaign(state)
    state["continuous"] = True
    # An explicit user budget remains binding even when automatic continuation is requested.
    if state["request"]["max_batches"] is not None:
        return
    state["continuation"] = {
        "enabled_at": _now(),
        "initial_batch_limit": campaign.attempt_limit,
        "schedule": list(campaign.schedule),
        "rounds": [],
    }
    state["budget"]["limits"]["batches"] = None


def _interrupted_round(campaign, isolated):
    """Recognize historical sibling attempts blocked before a batch was even created."""
    state = campaign.record
    if (not isolated or not campaign.continuous or not state["completed"]
            or state.get("pending_batches") or state.get("active_item") is not None):
        return []
    rounds = state["continuation"]["rounds"]
    if not rounds:
        return []
    first = rounds[-1]["after_attempt"] + 1
    positions = {n: campaign.schedule[n - 1] for n in range(first, campaign.attempt_limit + 1)
                 if campaign.items[campaign.schedule[n - 1]]["dataset_id"] not in isolated}
    failures = [row for row in state.get("failures", []) if row.get("attempt") in positions]
    if (len(failures) != len(positions) or {row["attempt"] for row in failures} != positions.keys()
            or any(row.get("reason") != UNSETTLED_CALL_REASON or row.get("batch_ref")
                   or row.get("item_index") != positions[row["attempt"]] for row in failures)):
        return []
    return sorted(positions)


def advance_round(campaign, *, isolated_on_resume=()):
    state = campaign.record
    # One full scope pass without a verified result is a blocker, not exhaustion.
    recent_start = max(1, campaign.started_count - len(campaign.items) + 1)
    progress = [row for row in state["completed"]
                if row.get("attempt", 0) >= recent_start]
    partial = [row for row in state.get("pending_batches", [])
               if row["attempt"] >= recent_start and any(
                   finding.get("status") == "partial_readback"
                   and finding["evidence_ref"] == row["batch_dir"]
                   for finding in current_campaign_findings(state, campaign.items[row["item_index"]])
               )]
    interrupted = [] if progress or partial else _interrupted_round(campaign, isolated_on_resume)
    if not progress and not partial and not interrupted:
        state["status"] = "unresolved"
        state["error"] = "完整一轮没有新增已核验回测结果，持续研究待恢复；失败不代表研究耗尽"
        state["continuation"]["stop_reason"] = "no_verified_progress"
        return False
    checkpoint = {
        "recorded_at": _now(), "after_attempt": campaign.started_count,
        "completed_batch_refs": [row["batch_dir"] for row in progress],
        "partial_readback_batch_refs": [row["batch_dir"] for row in partial],
        "pending_batch_refs": [row["batch_dir"] for row in state.get("pending_batches", [])],
        "review_kind": "incremental_evidence", "final_dataset_review": False,
    }
    if interrupted:
        checkpoint.update(review_kind="isolated_model_recovery", blocked_before_planning=interrupted,
                          isolated_datasets=sorted(isolated_on_resume))
    campaign.extend_schedule()
    checkpoint["next_attempts"] = list(range(checkpoint["after_attempt"] + 1, campaign.attempt_limit + 1))
    state["continuation"]["rounds"].append(checkpoint)
    state["continuation"].pop("stop_reason", None)
    return True
