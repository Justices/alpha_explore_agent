"""Discover a Regular schedule using the exact consumed catalog partitions."""

import json
from typing import Protocol

from alpha_research.domain.catalog_storage import CatalogKey, FrozenCatalog
from alpha_research.domain.requests import RegularRequest
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.workflows.regular.campaign.contracts import campaign_work_items
from alpha_research.workflows.regular.campaign.continuation import progress_checkpoint
from alpha_research.workflows.regular.scope import discover_regular_scope


class ScopeCatalog(Protocol):
    def consume(self, key: CatalogKey, usage: str) -> FrozenCatalog: ...


class IncompleteScope(TaskStorageError):
    def __init__(self, unresolved):
        super().__init__("REGULAR_SCOPE_UNRESOLVED")
        self.unresolved = unresolved


class _FrozenDiscovery:
    """No details fallback. A platform row without exact scope evidence stays unresolved."""

    def __init__(self, catalog):
        self.catalog = catalog
        self.support = {}

    def call(self, operation, **scope):
        if operation == "get_dataset_details":
            return None
        if operation != "get_datasets":
            raise ValueError("Unsupported scope operation")
        key = CatalogKey("datasets", scope["region"], scope["delay"], scope["universe"])
        frozen = self.catalog.consume(key, "scope-datasets:" + key.universe)
        self.support[key.universe] = str(frozen.evidence_id)
        return json.loads(frozen.raw)["rows"]


def continuation_checkpoint(window):
    verified = [row for row in window["recent"] if row["proofs"]]
    checkpoint = progress_checkpoint(
        window["after_attempt"], [row["batch_id"] for row in verified if row["status"] == "completed"],
        [row["batch_id"] for row in verified if row["status"] == "pending"],
        window["pending"], window["blocked"], window["isolated"],
    )
    if checkpoint is None:
        raise TaskStorageError("NO_VERIFIED_PROGRESS")
    first = window["after_attempt"] + 1
    return {**checkpoint, "next_attempts": list(range(first, first + len(window["next_combinations"]))),
            "facts": window}


def discover_schedule(research_id, request, catalog: ScopeCatalog):
    values = dict(request)
    if values.pop("workflow") != "regular":
        raise ValueError("Not a Regular request")
    original = RegularRequest(**values)
    settings = catalog.consume(CatalogKey("settings"), "scope-settings")
    gateway = _FrozenDiscovery(catalog)
    plan = discover_regular_scope(
        gateway, region=original.region,
        dataset_ids=list(original.dataset_ids) if original.dataset_ids else None,
        category=original.category, delay=original.delay, universe=original.universe,
        options=json.loads(settings.raw),
    )
    issues = plan["unresolved"]
    verified_empty = (original.mode == "campaign" and original.dataset_ids is None
                      and issues == [{"reason": "no_eligible_dataset_confirmed"}]
                      and plan["catalogs"] and all(row["count"] == 0 for row in plan["catalogs"]))
    if issues and not verified_empty:
        raise IncompleteScope(issues)
    items = campaign_work_items(plan)
    for item in items:
        if not item["category"]:
            raise IncompleteScope([{**item, "reason": "category_unverified"}])
        item["support_id"] = gateway.support[item["universe"]]
    return {"research_id": research_id, "items": items, "settings_id": str(settings.evidence_id),
            "catalogs": [{**row, "evidence_id": gateway.support[row["scope"]["universe"]]}
                         for row in plan["catalogs"]], "unresolved": []}
