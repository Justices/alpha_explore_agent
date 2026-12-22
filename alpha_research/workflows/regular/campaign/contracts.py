"""Campaign request identity, lifecycle contracts and work-item projections."""
import hashlib
import json
from itertools import zip_longest

from alpha_research.clock import utc_now_iso

_now = utc_now_iso


def _key(request):
    raw = json.dumps(request, sort_keys=True, ensure_ascii=False,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]




def campaign_can_resume(state):
    budget = state.get("budget", {})
    reviews = state.get("dataset_reviews", {})
    return ((state.get("continuous") is True and state.get("request", {}).get("max_batches") is None)
            or bool(state.get("running_batches") or state.get("pending_batches") or state.get("held_attempts"))
            or state.get("active_item") is not None
            or budget.get("used", {}).get("batches", 0) < budget.get("limits", {}).get("batches", 0)
            or any(_needs_dataset_review(receipt, reviews) for receipt in state.get("completed", [])))


def completed_item_indexes(state):
    """A settled round cannot hide another reserved round in the same scope."""
    items = state.get("items")
    if not isinstance(items, list):
        return set()
    unsettled = {
        entry["item_index"] for key in ("pending_batches", "running_batches") for entry in state.get(key, [])
        if isinstance(entry, dict) and type(entry.get("item_index")) is int
    }
    blocked = state.get("dataset_blocks", {})
    unsettled.update(i for i, item in enumerate(items) if item["dataset_id"] in blocked)
    if type(state.get("active_item")) is int:
        unsettled.add(state["active_item"])
    return {
        entry["item_index"] for entry in state.get("completed", [])
        if isinstance(entry, dict) and type(entry.get("item_index")) is int
        and 0 <= entry["item_index"] < len(items)
    } - unsettled


def _needs_dataset_review(receipt, reviews):
    return (bool(receipt.get("attribution_status") or receipt.get("reconciled"))
            and reviews.get(receipt["dataset_id"], {}).get("status")
            not in {"complete", "no_selection", "optimization_deferred"})




def campaign_work_items(plan):
    by_dataset = [
        [{"dataset_id": dataset["dataset_id"], "category": dataset["category"],
          "region": combo["region"], "delay": combo["delay"], "universe": combo["universe"]}
         for combo in dataset["combinations"]]
        for dataset in plan["datasets"]]
    return [item for round_items in zip_longest(*by_dataset)
            for item in round_items if item is not None]
