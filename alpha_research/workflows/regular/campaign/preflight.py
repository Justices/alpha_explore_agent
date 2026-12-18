"""Inspect a Campaign before admitting work. No calls, leases or journal changes."""
from pathlib import Path

from alpha_research.state.trusted_evidence import read_trusted_json

from alpha_research.agents.governance import ModelBudgetError, ModelCallLedger


def pending_attributions(campaign):
    return [row for row in campaign.get("completed", [])
            if isinstance(row, dict) and row.get("attribution_status") in {"pending", "unresolved"}
            and row.get("alpha_ids")]


def receipt_dataset(campaign, receipt):
    index = receipt.get("item_index")
    items = campaign.get("items", [])
    if type(index) is int and 0 <= index < len(items) and isinstance(items[index], dict):
        dataset = items[index].get("dataset_id")
        if dataset == receipt.get("dataset_id") and isinstance(dataset, str):
            return dataset
    return None


def preflight(workspace, campaign):
    datasets = {item["dataset_id"] for item in campaign.get("items", [])
                if isinstance(item, dict) and isinstance(item.get("dataset_id"), str)}
    blocked = {}
    reason = None
    try:
        pending = ModelCallLedger.inspect_pending(
            Path(workspace) / "state", "regular:campaign:" + campaign["campaign_id"])
    except (ModelBudgetError, OSError, RuntimeError, TypeError, KeyError):
        pending = []
        reason = "模型调用账本无法核验或用量待核对，禁止恢复"
    for row in pending:
        dataset = row["dataset_id"]
        evidence = "已有响应文件，须核验原回执" if row["response_present"] else "缺少原响应，不得重发"
        message = f"{dataset or '未绑定 Dataset'} · {row['task']} · {row['call_id']} · {evidence}"
        if dataset in datasets:
            blocked[dataset] = message
        elif row["status"] == "UNKNOWN":
            reason = "模型结果已确认为未知，原研究不可继续 · " + message
        else:
            reason = "未结算模型调用无法核验归属 · " + message
    paused = set(blocked)
    if paused and not datasets - paused:
        reason = "所有 Dataset 均有未结算模型调用 · " + next(iter(blocked.values()))
    receipts = pending_attributions(campaign)
    ready = [row for row in receipts if receipt_dataset(campaign, row) in datasets - paused]
    return {"pending": pending, "blocked": blocked, "global_error": reason,
            "attribution_pending": len(receipts),
            "attribution_ready": len(ready) if reason is None else 0}


def require_recovery(workspace, campaign, *, attribution_only=False):
    check = preflight(workspace, campaign)
    if check["global_error"]:
        raise ModelBudgetError(check["global_error"])
    if attribution_only and not check["attribution_ready"]:
        raise ValueError("没有可单独恢复的归因，请先核对未结算调用和原始回执")
    return check

def require_batch_recovery(workspace, target, *, context=None):
    """A directly selected batch cannot switch to an unaffected sibling."""
    if context is None:
        context = read_trusted_json(Path(target) / "batch_context.json", label="recovery batch")
    research_id = context.get("research_id")
    if not research_id:
        return  # Compatibility is validated separately by the original batch reader.
    for call in ModelCallLedger.inspect_pending(Path(workspace) / "state", research_id):
        if not context.get("dataset_id") or not call["dataset_id"] or call["dataset_id"] == context["dataset_id"]:
            raise ModelBudgetError("原批次有未结算或结果未知的模型调用，禁止重发 · " + call["call_id"])
