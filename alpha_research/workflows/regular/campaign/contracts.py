"""Campaign request identity and work-item projections."""
import hashlib
import json
from itertools import zip_longest


def campaign_key(request):
    raw = json.dumps(request, sort_keys=True, ensure_ascii=False,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def campaign_work_items(plan):
    by_dataset = [
        [{"dataset_id": dataset["dataset_id"], "category": combo.get("category", dataset["category"]),
          "region": combo["region"], "delay": combo["delay"], "universe": combo["universe"]}
         for combo in dataset["combinations"]]
        for dataset in plan["datasets"]]
    return [item for round_items in zip_longest(*by_dataset)
            for item in round_items if item is not None]
