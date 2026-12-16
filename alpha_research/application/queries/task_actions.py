"""Read-only task action projection and trusted recovery target selection.

The supervisor still owns execution admission, leases and recovery validation.
A projected action is advisory; it is recomputed before dispatch.
"""
from pathlib import Path

from alpha_research.domain.cognition_tasks import COGNITION_WORKFLOWS
from alpha_research.domain.research_contract import current_research_contract
from alpha_research.application.queries.research.progress import ResearchProgressQuery
from alpha_research.orchestration.recovery.task_resume import TaskRecoveryPlanner

ACTIVE = {"queued", "running", "recovering", "execution_unknown"}
RECOVERY_STATES = {"exited", "execution_unknown", "cancelled"}


def task_actions(row, binding):
    """Return action-to-target mapping; never accept a browser-supplied path."""
    actions = {}
    task_id = row["task_id"]
    status = row.get("status")
    workflow = row.get("workflow")
    if status in ACTIVE and not row.get("stop_requested"):
        actions["stop"] = task_id
    if not current_research_contract(row) or status not in RECOVERY_STATES:
        return actions
    outcome = row.get("outcome") or {}
    if workflow in COGNITION_WORKFLOWS:
        if outcome.get("exit_code") != 0 and outcome.get("result_status") not in {"CONFLICT", "PARTIAL"}:
            actions["recover"] = task_id
        return actions
    if status == "cancelled":
        return actions
    if workflow == "regular":
        campaigns = [
            item for item in ResearchProgressQuery(binding.root).campaigns()
            if binding.owns(item["path"]) and item.get("status") != "unreadable"
        ]
        pinned = outcome.get("campaign_id") or row.get("campaign_id")
        if pinned:
            campaigns = [item for item in campaigns if item.get("campaign_id") == pinned]
        if len(campaigns) == 1:
            campaign = campaigns[0]
            target = campaign["campaign_id"]
            models = row.get("models") or {}
            if campaign.get("contract_compatible") and models.get("lead") and models.get("executor"):
                if campaign.get("resumable"):
                    actions["resume"] = target
                if campaign.get("can_enable_continuation"):
                    actions["continue"] = target
            if status == "exited":
                actions["delete"] = target
            if campaign.get("has_summary"):
                actions["summary"] = target
            return actions
        if campaigns or pinned:
            return actions
    if workflow in {"regular", "super", "optimization"}:
        target = outcome.get("simulation_intent_ref")
        if isinstance(target, str) and Path(target).is_absolute():
            try:
                TaskRecoveryPlanner().command(binding, row, target, workflow)
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
                pass
            else:
                actions["recover"] = target
    return actions


def action_projection(row, binding):
    actions = task_actions(row, binding)
    return {
        "available_actions": [name for name in actions if name != "summary"],
        "summary_campaign_id": actions.get("summary"),
        "action_launch_id": row.get("launch_id"),
    }
