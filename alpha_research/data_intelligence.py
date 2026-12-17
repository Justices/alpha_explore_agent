"""Independent structural profile use cases consuming narrow read ports."""
from collections import Counter, defaultdict
from typing import Protocol
from alpha_research.domain.catalog import CatalogVersionChanged, dataset_category
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.intelligence_contracts import KnowledgeReader, RetainedCategoryDirectory, digest_value
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery
from alpha_research.state.fingerprint import fingerprint_json


class DatasetDirectory(Protocol):
    def datasets(self, region, delay, universe, *, refresh=False) -> dict: ...


class FieldDirectory(Protocol):
    def field_partition(self, *, region, delay, universe, dataset_id, refresh=False) -> dict: ...


class ScopeDatasetDirectory(Protocol):
    def scope_dataset_partition(self, *, region, delay, universe, pinned: str) -> dict: ...


class FieldSemanticReader(Protocol):
    def read(self, partition: dict, fields: list) -> list: ...


class DatasetSemanticReader(Protocol):
    def read(self, partition: dict) -> dict: ...


class DataIntelligence:
    """Independent read-only structural profiling use cases.

    The injected catalog is the only authority for available scope and members.
    No model call, simulation or research workflow is required.
    """
    def __init__(self, datasets: DatasetDirectory, fields: FieldDirectory,
                 knowledge: KnowledgeReader | None = None,
                 categories: RetainedCategoryDirectory | None = None,
                 field_semantics: FieldSemanticReader | None = None,
                 dataset_semantics: DatasetSemanticReader | None = None,
                 scope_datasets: ScopeDatasetDirectory | None = None):
        self.datasets = datasets
        self.fields = fields
        self.taxonomies = TaxonomyQuery(knowledge) if knowledge is not None else None
        self.category_source = categories
        self.field_semantics = field_semantics
        self.dataset_semantics = dataset_semantics
        self.scope_datasets = scope_datasets

    def _scope_classification(self, scope, catalog_sha256):
        """Resolve only the current local bytes matching the requested version."""
        digest_value(catalog_sha256)
        if self.scope_datasets is None or self.taxonomies is None:
            raise ValueError("全范围分类读取服务不可用")
        partition = self.scope_datasets.scope_dataset_partition(**scope, pinned=catalog_sha256)
        evidence = partition["evidence"]
        if (partition["scope"] != scope or evidence["scope"] != scope
                or evidence["kind"] != "dataset_scope_catalog"
                or evidence["sha256"] != catalog_sha256 or partition["snapshot_sha256"] != catalog_sha256
                or evidence["observed_at"] != partition["observed_at"]):
            raise CatalogVersionChanged("Dataset 目录范围或版本已变化，请重新查询分类概览")
        return partition, self.taxonomies.read(partition, "scope_dataset_taxonomy")

    def _scope_summary(self, scope, directory):
        digest = directory.get("snapshot_sha256")
        summary = {"status": "UNAVAILABLE", "catalog_sha256": digest, "sha256": None,
                   "coverage": None, "profile": None, "sample_count": None}
        if directory["complete"] is not True:
            return {**summary, "status": "INCOMPLETE"}
        try:
            partition, read = self._scope_classification(scope, digest)
            ids = {row["id"] for row in partition["rows"]}
            if (partition["observed_at"] != directory["observed_at"]
                    or len(ids) != len(partition["rows"]) or len(ids) != len(directory["datasets"])
                    or ids != {row["id"] for row in directory["datasets"]}):
                return {**summary, "status": "STALE"}
            profiles = read.get("classified_profiles", {})
            return {**summary, "status": read["taxonomy_status"], "sha256": read.get("taxonomy_sha256"),
                    "coverage": profiles.get("coverage"), "profile": profiles.get("scope_dataset_profile"),
                    "sample_count": read.get("sample_count")}
        except CatalogVersionChanged:
            return {**summary, "status": "STALE"}
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            return summary

    def scope_dataset_members(self, *, region, delay, universe, catalog_sha256, taxonomy_sha256):
        """Join classified members with native Category on one exact Dataset directory."""
        digest_value(taxonomy_sha256)
        scope = {"region": region, "delay": delay, "universe": universe}
        partition, read = self._scope_classification(scope, catalog_sha256)
        if read["taxonomy_status"] != "PROPOSED" or read["taxonomy_sha256"] != taxonomy_sha256:
            raise CatalogVersionChanged("Dataset 分类版本不可用或已变化，请重新查询分类概览")
        members = read["classified_profiles"]["dataset_members"]
        native = {row["id"]: row for row in partition["rows"]}
        assignments = read["research_classification"]["assignments"]
        items = []
        for member in members:
            identity = member["dataset_id"]
            row = native[identity]
            category = dataset_category(row.get("category"))
            items.append({"id": identity, "name": row.get("name"),
                          "category_id": category if isinstance(category, str) and category else None,
                          "classification_status": member["classification_status"],
                          "classification": assignments[identity],
                          "conflicting_axes": member["conflicting_axes"]})
        return {"scope": scope, "items": items, "catalog_sha256": catalog_sha256,
                "taxonomy_sha256": taxonomy_sha256}

    def categories(self, *, region, delay, universe, category=None, refresh=False, taxonomy=None):
        result = self.datasets.datasets(region, delay, universe, refresh=refresh)
        labels = {row["id"]: row["name"] for row in result["categories"]}
        groups = defaultdict(list)
        for row in result["datasets"]:
            for key in sorted(set(row["categories"])):
                groups[key].append(row)
        items = []
        for key in sorted(labels):
            if category is not None and category != key:
                continue
            datasets = groups[key]
            known = [row.get("field_count") for row in datasets
                     if type(row.get("field_count")) is int and row["field_count"] >= 0]
            items.append({"id": key, "name": labels[key], "dataset_count": len(datasets),
                          "reported_field_count_sum": sum(known) if len(known) == len(datasets) else None,
                          "field_count_reported_datasets": len(known),
                          "datasets": [{"id": row["id"], "name": row["name"],
                                        "field_count": row.get("field_count")} for row in datasets],
                          "evidence_kind": "PLATFORM",
                          "taxonomy_status": "PROPOSED" if taxonomy is not None else "NOT_FOUND",
                          "research_classification": taxonomy.classify(datasets) if taxonomy is not None else None})
        if category is not None and items and taxonomy is None and self.taxonomies is not None and self.category_source is not None:
            try:
                partition = self.category_source.category_partition(region=region, delay=delay, universe=universe,
                                                                    category_id=category)
                if (partition["observed_at"] != result["observed_at"]
                        or {row["id"] for row in partition["rows"]} != {row["id"] for row in items[0]["datasets"]}):
                    items[0]["taxonomy_status"] = "STALE"
                else:
                    items[0].update(self.taxonomies.read(partition, "category_taxonomy"))
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                items[0]["taxonomy_status"] = "UNAVAILABLE"
        if category is not None and category not in labels and result["complete"]:
            raise ValueError("Category 不属于当前平台数据目录")
        scope = {"region": region, "delay": delay, "universe": universe}
        scope_taxonomy = (self._scope_summary(scope, result)
                          if category is None and universe is not None else None)
        return {"kind": "categories", "source": result["source"],
                "scope": scope,
                "observed_at": result["observed_at"], "cache_status": result["cache_status"],
                "complete": result["complete"], "items": items,
                "category_count": len(labels), "unique_dataset_count": len(result["datasets"]),
                "uncategorized_count": result["uncategorized_count"],
                "scope_dataset_taxonomy": scope_taxonomy,
                "taxonomy_status": items[0]["taxonomy_status"] if category is not None and items else ("PROPOSED" if taxonomy is not None else "NOT_FOUND"),
                "categories": result["categories"], "datasets": result["datasets"]}

    def dataset(self, *, region, delay, universe, dataset_id, refresh=False, taxonomy=None):
        evidence = self.fields.field_partition(region=region, delay=delay, universe=universe,
                                                dataset_id=dataset_id, refresh=refresh)
        rows = evidence["rows"]
        counts = Counter(row.get("type") if isinstance(row.get("type"), str) and row["type"]
                         else "UNKNOWN" for row in rows)
        result = {"kind": "dataset", "source": "BRAIN", "scope": evidence["scope"],
                  "dataset": evidence["dataset"], "datasets": evidence["datasets"],
                  "categories": evidence["categories"], "observed_at": evidence["observed_at"],
                  "cache_status": evidence["cache_status"], "snapshot_sha256": evidence["snapshot_sha256"],
                  "complete": True, "scanned_field_count": len(rows),
                  "storage_type_groups": [{"type": key, "count": count, "evidence_kind": "PLATFORM"}
                                          for key, count in sorted(counts.items())],
                  "taxonomy_status": "NOT_FOUND", "research_classification": None}
        if taxonomy is not None:
            result["research_classification"] = taxonomy.classify(rows)
            result["taxonomy_status"] = "PROPOSED"
        elif self.taxonomies is not None:
            result.update(self.taxonomies.read(evidence, "dataset_taxonomy"))
        if self.dataset_semantics is not None:
            result["individual_dataset_semantics"] = self.dataset_semantics.read(evidence)
        if self.field_semantics is not None:
            semantic_rows = self.field_semantics.read(evidence, [
                {"id": row["id"], "definition_sha256": fingerprint_json(row)} for row in rows])
            semantic_counts = Counter(row["semantic_status"] for row in semantic_rows)
            result["field_semantic_coverage"] = {
                "total": len(rows), "proposed": semantic_counts["PROPOSED"],
                "missing": semantic_counts["NOT_FOUND"], "unknown": semantic_counts["UNKNOWN"],
                "stale": semantic_counts["STALE"],
                "unavailable": semantic_counts["UNAVAILABLE"],
                "catalog_sha256": evidence["snapshot_sha256"],
            }
            pending = [row for row, semantic in zip(rows, semantic_rows)
                       if semantic["semantic_status"] in {"NOT_FOUND", "STALE"}]
            describable = sum(any(isinstance(row.get(name), str) and row[name].strip()
                                  for name in ("name", "description")) for row in pending)
            taxonomy_call = result["taxonomy_status"] != "PROPOSED"
            dataset_call = result.get("individual_dataset_semantics", {}).get("status") not in {
                "PROPOSED", "UNKNOWN"}
            result["profile_build_plan"] = {
                "catalog_sha256": evidence["snapshot_sha256"],
                "taxonomy_sha256": result.get("taxonomy_sha256"),
                "target_count": len(rows), "already_proposed": semantic_counts["PROPOSED"],
                "already_unknown": semantic_counts["UNKNOWN"],
                "pending_model_fields": describable,
                "pending_definition_unknown": len(pending) - describable,
                "unavailable": semantic_counts["UNAVAILABLE"],
                "taxonomy_model_call": taxonomy_call,
                "dataset_model_call": dataset_call,
                "model_call_upper_bound": describable + int(taxonomy_call) + int(dataset_call),
                "status": "UNRESOLVED" if semantic_counts["UNAVAILABLE"] or
                          result["taxonomy_status"] == "UNAVAILABLE" or
                          result.get("individual_dataset_semantics", {}).get("status") == "UNAVAILABLE"
                          else "READY",
            }
        return result
