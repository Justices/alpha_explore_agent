"""Read-only task action projection and trusted recovery target selection.

The supervisor still owns execution admission, leases and recovery validation.
A projected action is advisory; it is recomputed before dispatch.
"""
from pathlib import Path

from alpha_research.domain.cognition_tasks import COGNITION_WORKFLOWS
from alpha_research.domain.research_contract import current_research_contract
from alpha_research.application.queries.research.progress import ResearchProgressQuery
from alpha_research.orchestration.recovery.task_resume import TaskRecoveryPlanner
from alpha_research.workflows.regular.batch_catalog import BatchCatalog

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
    if status == "execution_unknown":
        actions["acknowledge"] = task_id
    if status not in RECOVERY_STATES:
        return actions
    compatible = current_research_contract(row)
    outcome = row.get("outcome") or {}
    if workflow in COGNITION_WORKFLOWS:
        if compatible and outcome.get("exit_code") != 0 and outcome.get("result_status") not in {"CONFLICT", "PARTIAL"}:
            actions["recover"] = task_id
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
            if compatible and status != "cancelled" and campaign.get("contract_compatible") and models.get("lead") and models.get("executor"):
                if campaign.get("resumable"):
                    actions["resume"] = target
                if campaign.get("can_enable_continuation"):
                    actions["continue"] = target
            if status in {"exited", "cancelled"}:
                actions["delete"] = target
            if campaign.get("has_summary"):
                actions["summary"] = target
            return actions
        if campaigns or pinned:
            return actions
    if compatible and status != "cancelled" and workflow in {"regular", "super", "optimization"}:
        pinned = outcome.get("simulation_intent_ref")
        if isinstance(pinned, str) and Path(pinned).is_absolute():
            candidates = [Path(pinned)]
            if workflow == "regular" and candidates[0].name == "simulation_intent.json":
                candidates = [candidates[0].parent]
        elif workflow == "regular":
            candidates = list(BatchCatalog(runs_root=binding.root / "runs").unfinished())
        else:
            directory = "super_runs" if workflow == "super" else "optimization"
            candidates = list((binding.root / "state/research_v1_1" / directory).glob("*_simulation_intent.json"))
        valid = []
        for target in candidates:
            try:
                TaskRecoveryPlanner().command(binding, row, str(target), workflow)
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
                continue
            valid.append(str(target))
        if len(set(valid)) == 1:
            actions["recover"] = valid[0]
    return actions


def action_projection(row, binding):
    actions = task_actions(row, binding)
    return {
        "available_actions": [name for name in actions if name != "summary"],
        "summary_campaign_id": actions.get("summary"),
        "action_launch_id": row.get("launch_id"),
        "action_notice": ("旧执行契约不可恢复" if not current_research_contract(row) else
                          "未确认唯一可恢复证据；请核对任务详情及高级诊断"
                          if row.get("status") in RECOVERY_STATES and not any(k in actions for k in ("recover", "resume", "continue")) else None),
    }
