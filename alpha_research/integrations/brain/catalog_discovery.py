"""Read-only platform discovery shared by independent intelligence consumers.

Each request visits at most one Dataset partition. The cursor binds the
account, origin, scope, filters, partition list and (within a partition) exact
snapshot digest. No unverified global field search or total is assumed.
"""
import re

from alpha_research.integrations.brain.common import PlatformError
from typing import Protocol
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.state.fingerprint import fingerprint_json


from alpha_research.domain.catalog import dataset_category, category_matches
from alpha_research.domain.field_filters import FieldFilters, field_catalog_metadata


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


class PartitionSource(Protocol):
    def identity(self) -> tuple[str, str]: ...
    def read_partition(self, *, region, delay, universe, dataset, refresh=False, pinned=None) -> dict: ...


class FieldCatalogQuery:
    """No model, simulation, task admission or independent HTTP client."""

    def __init__(self, partitions: PartitionSource, datasets, native_filter=None):
        self.partitions = partitions
        self.datasets = datasets
        self.native_filter = native_filter

    def query(self, *, region, delay, universe, dataset_id=None, category=None,
              q="", field_type=None, cursor=None, page_size=25, refresh=False, filters=None,
              filter_source="snapshot"):
        scope = SimulationSettings.scope({"region": region, "delay": delay,
                                          "universe": universe})
        if (type(page_size) is not int or not 1 <= page_size <= 100
                or not isinstance(q, str) or len(q) > 200
                or field_type not in (None, "MATRIX", "VECTOR", "GROUP")
                or type(refresh) is not bool):
            raise ValueError("字段目录筛选参数无效")
        predicate = FieldFilters(q=q, field_type=field_type, filters=filters)
        if filter_source not in {"snapshot", "platform"}:
            raise ValueError("字段筛选来源无效")
        native_params = predicate.platform_parameters() if filter_source == "platform" else {}
        if native_params and self.native_filter is None:
            raise ValueError("平台原生筛选不可用")
        if refresh and cursor is not None:
            raise ValueError("刷新须从首页开始")
        catalog = self.datasets(region, delay, universe, category,
                                refresh=refresh and dataset_id is None)
        if not catalog["complete"]:
            raise PlatformError("dataset catalog incomplete")
        partitions = sorted(catalog["datasets"], key=lambda row: row["id"])
        if dataset_id is not None:
            partitions = [row for row in partitions if row["id"] == dataset_id]
            if not partitions:
                raise ValueError("Dataset 不属于当前范围")
        account, origin = self.partitions.identity()
        binding = fingerprint_json({"account": account, "origin": origin, "scope": scope,
                           "category": category, "dataset": dataset_id, "q": q,
                           "type": field_type, "filters": predicate.criteria, "filter_source": filter_source, "page_size": page_size,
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
                  "consistency": "partition_snapshot", "remaining_partitions": len(partitions) - partition,
                  "filter_source": "platform" if native_params else "snapshot"}
        if not partitions:
            if cursor is not None:
                raise ValueError("字段目录游标无效")
            return {**result, "complete": True, "total": 0}
        if partition >= len(partitions):
            raise ValueError("字段目录游标无效")
        selected = partitions[partition]
        dataset = selected["id"]
        evidence = self.partitions.read_partition(region=region, delay=delay, universe=universe,
                                       dataset=dataset, refresh=refresh, pinned=None if native_params else pinned)
        rows, digest = evidence["rows"], evidence["snapshot_sha256"]
        query_digest = digest
        missing = {}
        display_rows = {row['id']: row for row in rows}
        if native_params:
            remote, observed, source = self.native_filter(scope, dataset, native_params, refresh=refresh)
            ids = {row["id"] for row in remote}
            if len(ids) != len(remote) or ids - {row["id"] for row in rows}:
                raise ValueError("平台筛选包含当前完整目录未收录的字段，请刷新字段目录后重试")
            for row in remote:
                owner = row.get("dataset")
                owner = owner.get("id") if isinstance(owner, dict) else owner
                if owner != dataset or any(key in row and row[key] != scope[key]
                                           for key in ("region", "delay", "universe")):
                    raise ValueError("平台筛选字段范围与当前 Dataset 不一致")
                canonical = display_rows[row["id"]]
                if any(key in row and row[key] != canonical.get(key)
                       for key in ("type", "description")):
                    raise ValueError("平台筛选字段定义已变化，请刷新完整字段目录后重试")
            # Membership and display metadata come from the same native response.
            # The admitted definition and hash still come from the complete snapshot.
            display_rows = {row["id"]: row for row in remote}
            query_digest = fingerprint_json({"catalog": digest, "native": remote, "observed_at": observed})
            if pinned is not None and pinned != query_digest:
                raise ValueError("平台筛选结果已变化，请从首页重新查询")
            matches = sorted((row for row in rows if row["id"] in ids), key=lambda row: row["id"])
            result.update(filter_observed_at=observed, filter_cache_status=source)
        else:
            matches = sorted((row for row in rows if predicate.matches(row)), key=lambda row: row["id"])
            missing = predicate.missing_metadata(rows)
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
                  "description": row.get("description"), **field_catalog_metadata(display_rows[row["id"]])} for row in matches[offset:end]]
        if end < len(matches):
            next_cursor = f"{binding}:{partition}:{end}:{query_digest}"
            completed = partition
        elif partition + 1 < len(partitions):
            next_cursor = f"{binding}:{partition + 1}:0:-"
            completed = partition + 1
        else:
            next_cursor = None
            completed = partition + 1
        return {**result, "items": items, "partition_dataset_id": dataset,
                "filter_metadata_missing": missing, "query_snapshot_sha256": query_digest,
                "metadata_source": "platform_filter" if native_params else "canonical_snapshot",
                "pyramid_multiplier_missing_count": sum(
                    field_catalog_metadata(display_rows[row["id"]])["pyramid_multiplier"] is None for row in matches),
                "partition_total": len(matches), "completed_partitions": completed,
                "remaining_partitions": len(partitions) - completed,
                "prestudy_field_count": len(eligible),
                "total": len(matches) if len(partitions) == 1 else None,
                "complete": next_cursor is None, "next_cursor": next_cursor,
                "snapshot_sha256": digest, "observed_at": evidence["observed_at"],
                "cache_status": evidence["cache_status"]}
