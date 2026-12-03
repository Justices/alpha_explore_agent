"""Campaign request identity, lifecycle contracts and work-item projections."""
import hashlib
import json
from datetime import datetime, timezone
from itertools import zip_longest

def _now():
    return datetime.now(timezone.utc).isoformat()


def _key(request):
    raw = json.dumps(request, sort_keys=True, ensure_ascii=False,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]




def campaign_can_resume(state):
    budget = state.get("budget", {})
    reviews = state.get("dataset_reviews", {})
    return (state.get("active_item") is not None
            or budget.get("used", {}).get("batches", 0) < budget.get("limits", {}).get("batches", 0)
            or any(_needs_dataset_review(receipt, reviews) for receipt in state.get("completed", [])))


def _needs_dataset_review(receipt, reviews):
    return (bool(receipt.get("attribution_status") or receipt.get("reconciled"))
            and reviews.get(receipt["dataset_id"], {}).get("status")
            not in {"complete", "no_selection", "optimization_deferred"})




def _work_items(plan):
    by_dataset = [
        [{"dataset_id": dataset["dataset_id"], "category": dataset["category"],
          "region": combo["region"], "delay": combo["delay"], "universe": combo["universe"]}
         for combo in dataset["combinations"]]
        for dataset in plan["datasets"]]
    return [item for round_items in zip_longest(*by_dataset)
            for item in round_items if item is not None]


def _subtask_summary(state):
    groups = {}
    completed = {entry["item_index"] for entry in state["completed"]}
    fully_completed = {entry["item_index"] for entry in state["completed"]
                       if entry.get("field_research_status") != "partial"}
    failures = {}
    for failure in state.get("failures", []):
        failures.setdefault(failure["item_index"], []).append(failure)
    for index, item in enumerate(state["items"]):
        group = groups.setdefault(item["dataset_id"], {
            "dataset_id": item["dataset_id"], "combinations": [],
            "completed_batches": 0, "status": "eligible"})
        if index == state.get("active_item"):
            status = state["status"]
            group["status"] = status
        elif index in completed:
            status = "completed" if index in fully_completed else "partial"
            if status == "partial" and group["status"] == "eligible":
                group["status"] = "partial"
        elif index in failures:
            status = "unresolved"
            group["status"] = "unresolved"
        elif state["status"] in {"budget_complete", "scope_complete", "partial", "unresolved"}:
            status = "skipped_budget"
        else:
            status = "eligible"
        group["combinations"].append({
            "region": item["region"], "delay": item["delay"],
            "universe": item["universe"], "status": status,
            "failure_history": failures.get(index, [])})
    for entry in state["completed"]:
        groups[entry["dataset_id"]]["completed_batches"] += 1
    for group in groups.values():
        review = state.get("dataset_reviews", {}).get(group["dataset_id"])
        if review:
            group["dataset_review"] = review
        if group["status"] != "eligible":
            continue
        if all(item["status"] == "completed" for item in group["combinations"]):
            group["status"] = "covered"
        elif state["status"] in {"budget_complete", "scope_complete", "partial", "unresolved"}:
            group["status"] = "partial_budget"
    return [groups[key] for key in sorted(groups)]
