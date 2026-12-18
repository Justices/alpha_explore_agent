"""Repair Campaign attribution without access to the simulator or generation pipeline."""
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.campaign.preflight import preflight
from alpha_research.workflows.regular.campaign_report import write_campaign_summary


def recover_attribution(state, path, *, reviews, repository, stop_flag, workspace):
    campaign_id = state["campaign_id"]
    completed = []
    unresolved = []
    for receipt in state["completed"]:
        if receipt.get("attribution_status") not in {"pending", "unresolved"} or not receipt.get("alpha_ids"):
            continue
        dataset = receipt["dataset_id"]
        check = preflight(workspace, state)
        reason = check["global_error"] or check["blocked"].get(dataset)
        if stop_flag and stop_flag.exists():
            reason = "已请求停止"
        if not reason:
            try:
                if reviews.restore_attribution("regular:campaign:" + campaign_id, receipt):
                    completed.append(receipt["batch_dir"])
                else:
                    reason = "原归因仍待核对"
            except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                reason = "归因或原始回执核验失败 · " + type(exc).__name__
            repository.save(state, path)
        if reason:
            unresolved.append({"dataset_id": dataset, "batch_dir": receipt["batch_dir"], "reason": reason})
        write_progress(f"{dataset} · {reason or '已恢复原回测归因'}")
    summary = path.with_name(campaign_id + "_summary.json")
    write_campaign_summary(state, summary)
    return {"campaign_id": campaign_id, "status": "unresolved" if unresolved else "attribution_complete",
            "attribution_only": True, "attributions_restored": len(completed),
            "unresolved": unresolved, "completed": state["completed"], "budget": state["budget"],
            "remaining_items": state.get("remaining_items", []), "pending_batches": state.get("pending_batches", []),
            "state_path": str(path), "summary_path": str(summary)}
