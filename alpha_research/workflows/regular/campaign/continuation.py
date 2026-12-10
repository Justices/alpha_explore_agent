"""Explicit continuation policy, separate from immutable scope and POST evidence."""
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


def advance_round(campaign):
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
    if not progress and not partial:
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
    campaign.extend_schedule()
    checkpoint["next_attempts"] = list(range(checkpoint["after_attempt"] + 1, campaign.attempt_limit + 1))
    state["continuation"]["rounds"].append(checkpoint)
    state["continuation"].pop("stop_reason", None)
    return True
