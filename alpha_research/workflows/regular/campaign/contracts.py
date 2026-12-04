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
