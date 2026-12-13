"""Read-only platform discovery shared by independent intelligence consumers.

Each request visits at most one Dataset partition. The cursor binds the
account, origin, scope, filters, partition list and (within a partition) exact
snapshot digest. No unverified global field search or total is assumed.
"""
import hashlib
import json
import re

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.state.fingerprint import fingerprint_json


def dataset_category(value):
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict):
        return value.get("id") or value.get("name")
    return None


def category_matches(value, expected):
    labels = (value.get("id"), value.get("name")) if isinstance(value, dict) else (value,)
    return isinstance(expected, str) and any(
        isinstance(label, str) and label.strip().casefold() == expected.strip().casefold()
        for label in labels)


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _cursor(value, binding):
    if value is None:
        return 0, 0, None
    if not isinstance(value, str) or len(value) > 300:
        raise ValueError("字段目录游标无效")
    match = re.fullmatch(r"([0-9a-f]{64}):([0-9]{1,8}):([0-9]{1,8}):([0-9a-f]{64}|-)", value)
    if match is None or match[1] != binding:
        raise ValueError("字段目录或筛选条件已变化，请从首页重新查询")
    partition, offset = int(match[2]), int(match[3])
    digest = None if match[4] == "-" else match[4]
    if (offset == 0) != (digest is None):
        raise ValueError("字段目录游标无效")
    return partition, offset, digest


class FieldCatalogQuery:
    """No model, simulation, task admission or independent HTTP client."""

    def __init__(self, service, datasets):
        self.service = service
        self.datasets = datasets

    def read_partition(self, *, region, delay, universe, dataset, refresh=False, pinned=None):
        """Read a verified Dataset partition after caller proves membership."""
        runtime = self.service.catalog
        repository = runtime.snapshots
        origin = runtime.transport.client.base_url
        params = {"region": region, "delay": delay, "universe": universe,
                  "dataset_id": dataset}
        query = CatalogQuery.create("get_datafields", params, origin)
        path = repository.path_for(query.relative)
        # Maintenance itself owns the shared catalog lease. Do not nest it.
        with repository.lease():
            snapshot, digest, _ = repository.cached(path, query.expected, query.rows_key)
        source = "research_snapshot"
        if snapshot is None or refresh:
            if pinned is not None:
                raise ValueError("字段目录快照已失效，请从首页重新查询")
            maintain = self.service.catalog_maintenance
            if refresh:
                maintain.pull("get_datafields", params)
            else:
                maintain.prepare("get_datafields", params)
            source = "catalog_prepared"
            with repository.lease():
                snapshot, digest, _ = repository.cached(path, query.expected, query.rows_key)
        if snapshot is None or digest is None:
            raise PlatformError("field catalog snapshot unavailable")
        if pinned is not None and pinned != digest:
            raise ValueError("字段目录快照已变化，请从首页重新查询")
        rows = snapshot[query.rows_key]
        # Do not silently accept a row whose declared Dataset differs.
        for row in rows:
            owner = row.get("dataset")
            owner = owner.get("id") if isinstance(owner, dict) else owner
            if owner != dataset:
                raise PlatformError("field catalog dataset identity mismatch")
        return {"rows": rows, "snapshot_sha256": digest,
                "observed_at": snapshot["metadata"]["fetched_at"], "cache_status": source}

    def query(self, *, region, delay, universe, dataset_id=None, category=None,
              q="", field_type=None, cursor=None, page_size=25, refresh=False):
        scope = SimulationSettings.scope({"region": region, "delay": delay,
                                          "universe": universe})
        if (type(page_size) is not int or not 1 <= page_size <= 100
                or not isinstance(q, str) or len(q) > 200
                or field_type not in (None, "MATRIX", "VECTOR", "GROUP")
                or type(refresh) is not bool):
            raise ValueError("字段目录筛选参数无效")
        if refresh and cursor is not None:
            raise ValueError("刷新须从首页开始")
        catalog = self.datasets(region, delay, universe, category, refresh=refresh)
        if not catalog["complete"]:
            raise PlatformError("dataset catalog incomplete")
        partitions = sorted(catalog["datasets"], key=lambda row: row["id"])
        if dataset_id is not None:
            partitions = [row for row in partitions if row["id"] == dataset_id]
            if not partitions:
                raise ValueError("Dataset 不属于当前范围")
        runtime = self.service.catalog
        repository = runtime.snapshots
        account = repository.account_namespace()
        origin = runtime.transport.client.base_url
        if not account:
            raise PlatformError("catalog account identity unavailable")
        binding = _digest({"account": account, "origin": origin, "scope": scope,
                           "category": category, "dataset": dataset_id, "q": q,
                           "type": field_type, "page_size": page_size,
                           "partitions": partitions, "catalog_observed_at": catalog["observed_at"]})
        partition, offset, pinned = _cursor(cursor, binding)
        result = {"source": "BRAIN", "scope": {"region": region, "delay": delay,
                  "universe": universe}, "dataset_id": dataset_id, "items": [],
                  "total": None, "complete": False, "next_cursor": None,
                  "partition_count": len(partitions), "completed_partitions": partition,
                  "datasets": catalog["datasets"], "categories": catalog["categories"],
                  "observed_at": None, "snapshot_sha256": None,
                  "cache_status": None, "page_size": page_size,
                  "scan_mode": "sequential_dataset_partitions",
                  "consistency": "partition_snapshot", "remaining_partitions": len(partitions) - partition}
        if not partitions:
            if cursor is not None:
                raise ValueError("字段目录游标无效")
            return {**result, "complete": True, "total": 0}
        if partition >= len(partitions):
            raise ValueError("字段目录游标无效")
        selected = partitions[partition]
        dataset = selected["id"]
        evidence = self.read_partition(region=region, delay=delay, universe=universe,
                                       dataset=dataset, refresh=refresh, pinned=pinned)
        rows, digest = evidence["rows"], evidence["snapshot_sha256"]
        needle = q.casefold()
        matches = sorted((row for row in rows
                          if (field_type is None or row.get("type") == field_type)
                          and needle in (row["id"] + " " + str(row.get("description") or "")).casefold()),
                         key=lambda row: row["id"])
        if offset > len(matches) or (offset and offset == len(matches)):
            raise ValueError("字段目录游标无效")
        end = min(offset + page_size, len(matches))
        eligible = sorted(row["id"] for row in rows
                          if row.get("type") in ("MATRIX", "VECTOR")
                          and isinstance(row.get("description"), str) and row["description"].strip())
        indexes = {field_id: index for index, field_id in enumerate(eligible)}
        items = [{"id": row["id"], "dataset_id": dataset,
                  "definition_sha256": fingerprint_json(row),
                  "prestudy_eligible": row["id"] in indexes,
                  "prestudy_index": indexes.get(row["id"]),
                  "category_ids": selected["categories"], "type": row.get("type"),
                  "description": row.get("description"), "coverage": row.get("coverage"),
                  "date_coverage": row.get("dateCoverage"), "alpha_count": row.get("alphaCount"),
                  "units": row.get("units")} for row in matches[offset:end]]
        if end < len(matches):
            next_cursor = f"{binding}:{partition}:{end}:{digest}"
            completed = partition
        elif partition + 1 < len(partitions):
            next_cursor = f"{binding}:{partition + 1}:0:-"
            completed = partition + 1
        else:
            next_cursor = None
            completed = partition + 1
        return {**result, "items": items, "partition_dataset_id": dataset,
                "partition_total": len(matches), "completed_partitions": completed,
                "remaining_partitions": len(partitions) - completed,
                "prestudy_field_count": len(eligible),
                "total": len(matches) if len(partitions) == 1 else None,
                "complete": next_cursor is None, "next_cursor": next_cursor,
                "snapshot_sha256": digest, "observed_at": evidence["observed_at"],
                "cache_status": evidence["cache_status"]}
