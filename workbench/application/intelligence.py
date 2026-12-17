"""Composition and request boundary for independent cognition.

No task admission or Research Agent orchestration is invoked by these
manual publication and query use cases.
"""
from alpha_research.data_intelligence import DataIntelligence
from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.knowledge.classification_graph import ClassificationGraph
from alpha_research.knowledge.field_semantic_query import FieldSemanticQuery
from alpha_research.knowledge.dataset_semantic_query import DatasetSemanticQuery
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, digest_value
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.knowledge.taxonomy_publication import TaxonomyPublication, CategoryTaxonomyPublication
from alpha_research.knowledge.taxonomy_refresh import TaxonomyRefresh
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery
from alpha_research.knowledge.taxonomy_revision import revision
from alpha_research.research_intelligence import ResearchIntelligence
from alpha_research.state.project_layout import ProjectLayout
from alpha_research.application.queries.pagination import page_rows, validate_page, validate_search, matches_query
from alpha_research.state.fingerprint import fingerprint_json


_SCOPE_FILTERS = {
    "all": lambda row: True,
    "unclassified": lambda row: row["classification_status"] == "UNCLASSIFIED",
    "conflict": lambda row: row["classification_status"] == "CONFLICT",
    "uncategorized": lambda row: row["category_id"] is None,
}


class WorkbenchIntelligence:
    def __init__(self, catalog, state_root):
        self.catalog = catalog
        self.repository = IntelligenceRepository(ProjectLayout.discover().catalog_root(state_root))
        self.field_semantics = FieldSemanticQuery(self.repository)
        self.dataset_semantics = DatasetSemanticQuery(self.repository)
        self.data = DataIntelligence(catalog, catalog, self.repository, catalog,
                                     field_semantics=self.field_semantics,
                                     dataset_semantics=self.dataset_semantics,
                                     scope_datasets=catalog)
        self.category_taxonomy = CategoryTaxonomyPublication(catalog, self.repository)
        self.taxonomy = TaxonomyPublication(catalog, self.repository)
        self.taxonomy_refresh = TaxonomyRefresh(self.repository, self.repository, verify=catalog.verify_catalog_evidence)
        self.research = ResearchIntelligence(catalog, self.repository)
        self.graph = ClassificationGraph(catalog, catalog, self.repository)

    def enrich_fields(self, result):
        if not result.get("items"):
            return result
        scope, dataset_id = result["scope"], result["partition_dataset_id"]
        try:
            partition = self.catalog.field_partition(**scope, dataset_id=dataset_id)
            if partition["snapshot_sha256"] != result["snapshot_sha256"]:
                raise ValueError("field query and semantic evidence snapshots differ")
            items = self.field_semantics.read(partition, result["items"])
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            items = [{**row, "semantic_status": "UNAVAILABLE", "semantic_sha256": None,
                      "semantic_claims": [], "semantic_observations_status": "UNKNOWN"} for row in result["items"]]
        return {**result, "items": items}

    def field_member_page(self, *, region, delay, universe, dataset_id, page=1, page_size=25,
                          q="", axis=None, label=None, version=None):
        """Read one bounded page from exact catalog and optional taxonomy evidence."""
        validate_page(page, page_size)
        needle = validate_search(q, "asc")
        if (axis is None) != (label is None) or any(
                not isinstance(value, str) or not value or len(value) > 120
                for value in (axis, label) if value is not None):
            raise ValueError("invalid field classification filter")
        partition = self.catalog.field_partition(region=region, delay=delay, universe=universe,
                                                 dataset_id=dataset_id)
        taxonomy = TaxonomyQuery(self.repository).read(partition, "dataset_taxonomy")
        profiles = taxonomy.get("classified_profiles", {})
        classified = {row["field_id"]: row for row in profiles.get("field_members", [])}
        stamp = fingerprint_json({"catalog": partition["evidence"],
                                  "taxonomy_sha256": taxonomy.get("taxonomy_sha256"),
                                  "taxonomy_status": taxonomy["taxonomy_status"],
                                  "q": q, "axis": axis, "label": label, "page_size": page_size})
        if (page > 1 and version is None) or (version is not None and version != stamp):
            raise ValueError("field profile evidence changed; restart from first page")
        rows = []
        for raw in sorted(partition["rows"], key=lambda row: row["id"]):
            member = classified.get(raw["id"])
            tags = member["classification"] if member else []
            if axis is not None and not any(tag["axis"] == axis and tag["label"] == label for tag in tags):
                continue
            if not matches_query(raw, needle, ("id", "name", "description")):
                continue
            rows.append({"id": raw["id"], "name": raw.get("name"),
                         "description": raw.get("description"), "type": raw.get("type"),
                         "units": raw.get("units"), "definition_sha256": fingerprint_json(raw),
                         "classification": tags,
                         "classification_status": member["classification_status"] if member else "UNKNOWN",
                         "conflicting_axes": member["conflicting_axes"] if member else [],
                         "family_ids": member["family_ids"] if member else [],
                         "profile_id": member["profile_id"] if member else None,
                         "profile_version": member["version"] if member else None})
        selected = page_rows(rows, page=page, page_size=page_size)
        selected["items"] = self.field_semantics.read(partition, selected["items"])
        return {**selected, "version": stamp, "scope": partition["scope"],
                "dataset_id": dataset_id, "catalog_sha256": partition["snapshot_sha256"],
                "taxonomy_status": taxonomy["taxonomy_status"],
                "taxonomy_sha256": taxonomy.get("taxonomy_sha256"),
                "coverage": profiles.get("coverage"),
                "families": [{"id": row["family_id"], "label": row["label"],
                              "count": row["member_count"], "version": row["version"]}
                             for row in profiles.get("field_families", [])]}

    def category_structure(self, *, region, delay, universe, category=None, refresh=False,
                           page=1, page_size=20, q="", direction="asc"):
        """Return bounded Category summaries or one Category's Dataset members."""
        validate_page(page, page_size)
        needle = validate_search(q, direction)
        result = self.data.categories(
            region=region, delay=delay, universe=universe,
            category=category, refresh=refresh,
        )
        base = {key: value for key, value in result.items() if key not in {"datasets", "categories"}}
        if category is not None:
            row = result["items"][0] if result["items"] else None
            members = [] if row is None else [
                item for item in row.get("datasets", [])
                if matches_query(item, needle, ("id", "name"))
            ]
            members.sort(key=lambda item: item["id"], reverse=direction == "desc")
            selected = page_rows(members, page=page, page_size=page_size)
            return {
                **base,
                "items": [] if row is None else [{**row, "datasets": selected["items"]}],
                "view": "category_members",
                "page": selected["page"],
                "page_size": selected["page_size"],
                "total": selected["total"],
                "total_pages": selected["total_pages"],
            }
        summaries = [{key: value for key, value in row.items() if key != "datasets"}
                     for row in result["items"]]
        summaries = [row for row in summaries if matches_query(row, needle, ("id", "name"))]
        summaries.sort(key=lambda row: row["id"], reverse=direction == "desc")
        return {
            **base,
            **page_rows(summaries, page=page, page_size=page_size),
            "view": "categories",
        }

    def scope_member_page(self, *, region, delay, universe, catalog_sha256, taxonomy_sha256,
                          member_filter="all", page=1, page_size=20, q="", version=None):
        validate_page(page, page_size)
        needle = validate_search(q, "asc")
        if member_filter not in _SCOPE_FILTERS:
            raise ValueError("全范围 Dataset 筛选条件无效")
        if not catalog_sha256 or not taxonomy_sha256 or (page > 1 and not version):
            raise CatalogVersionChanged("缺少分类或分页版本，请重新查询分类概览")
        scope = {"region": region, "delay": delay, "universe": universe}
        stamp = fingerprint_json({"scope": scope, "catalog_sha256": catalog_sha256,
                                  "taxonomy_sha256": taxonomy_sha256, "filter": member_filter,
                                  "q": needle, "page_size": page_size})
        if version is not None and digest_value(version) != stamp:
            raise CatalogVersionChanged("分类范围或筛选条件已变化，请从第一页重新查询")
        result = self.data.scope_dataset_members(
            **scope, catalog_sha256=catalog_sha256, taxonomy_sha256=taxonomy_sha256)
        include = _SCOPE_FILTERS[member_filter]
        rows = [row for row in result["items"] if include(row) and (
            matches_query(row, needle, ("id", "name")) or any(
                matches_query(tag, needle, ("axis", "label")) for tag in row["classification"]))]
        # The canonical Dataset projection is ordered by unique member ID.
        return {**result, **page_rows(rows, page=page, page_size=page_size),
                "view": "scope_members", "version": stamp, "filter": member_filter}

    def publish(self, path, request):
        common = {"region", "delay", "universe", "dataset_id", "producer", "expected"}
        if path == "/api/data-intelligence/taxonomy" and request.get("operation") in ("preview", "revise"):
            publish = request["operation"] == "revise"
            fields = {"operation", "kind", "region", "delay", "universe", "dataset_id", "category_id",
                      "expected", "specification", "reviews", "reason"}
            if set(request) != (fields | ({"impact_sha256"} if publish else set())) or request["kind"] not in (
                    "scope_dataset_taxonomy", "category_taxonomy", "dataset_taxonomy"):
                raise ValueError("修订参数无效")
            key = KnowledgeKey(**self.catalog.profile_identity(), entity_id="default",
                               **{k: request[k] for k in ("kind", "region", "delay", "universe",
                                                         "dataset_id", "category_id")})
            result = revision(self.repository, key, self.catalog.read_verified_catalog, request,
                              publisher=self.repository if publish else None)
            return (409 if result["status"] == "CONFLICT" else 200), result
        if path == "/api/data-intelligence/taxonomy":
            if set(request) != common | {"rules", "exclusive_axes"}:
                raise ValueError("分类发布参数无效")
            result = self.taxonomy.publish(**request)
        elif path == "/api/data-intelligence/category-taxonomy":
            if set(request) != (common - {"dataset_id"}) | {"category_id", "rules", "exclusive_axes"}:
                raise ValueError("类别分类发布参数无效")
            result = self.category_taxonomy.publish(**request)
        elif path == "/api/data-intelligence/refresh-taxonomy":
            scope_keys = {"region", "delay", "universe", "producer", "expected"}
            target = set(request) - scope_keys
            if target not in ({"dataset_id"}, {"category_id"}) or not scope_keys <= set(request):
                raise ValueError("分类更新参数无效")
            params = {k: v for k, v in request.items() if k not in {"producer", "expected"}}
            if "dataset_id" in params:
                partition = self.catalog.field_partition(**params, retain=True)
                kind = "dataset_taxonomy"
            else:
                partition = self.catalog.category_partition(**params, retain=True)
                kind = "category_taxonomy"
            result = self.taxonomy_refresh.refresh(partition, kind, expected=request["expected"],
                                                   producer=request["producer"])
        elif path == "/api/research-intelligence/directions":
            if set(request) != common | {"direction_id", "direction"}:
                raise ValueError("研究方向发布参数无效")
            result = self.research.publish_direction(**request)
        else:
            raise ValueError("认知操作无效")
        return (409 if result["status"] == "CONFLICT" else 200), result

    def direction(self, *, region, delay, universe, dataset_id, direction_id=None, after=None, limit=25):
        partition = self.catalog.field_partition(region=region, delay=delay, universe=universe,
                                                  dataset_id=dataset_id)
        if direction_id is None:
            return self.repository.directions(partition, after=after, limit=limit)
        if after is not None or limit != 25:
            raise ValueError("single direction query does not accept pagination")
        key = KnowledgeKey.from_evidence(partition["evidence"], "research_direction", direction_id)
        result = self.repository.latest(key)
        if result["status"] == "AVAILABLE":
            if result["record"]["evidence"]["sha256"] != partition["snapshot_sha256"]:
                return {**result, "status": "STALE"}
        return result

    def assets(self, *, region, delay, universe, dataset_id, kind, after=None, limit=25):
        partition = self.catalog.field_partition(region=region, delay=delay, universe=universe,
                                                  dataset_id=dataset_id)
        return self.repository.research_assets(partition, kind, after=after, limit=limit)

    def history(self, *, region, delay, universe, dataset_id=None, category_id=None,
                direction_id=None, offset=0, limit=25, view="versions", kind=None, entity_id=None, sha256=None):
        scope = {"region": region, "delay": delay, "universe": universe}
        if kind is not None:
            if kind not in {"dataset_semantics", "field_semantics", "field_family_semantics",
                            "scope_dataset_taxonomy", "category_taxonomy", "dataset_taxonomy"} or direction_id:
                raise ValueError("画像知识类型无效")
            if kind.endswith("_taxonomy") and entity_id not in (None, "default"):
                raise ValueError("分类实体无效")
            if kind == "dataset_semantics" and entity_id != dataset_id:
                raise ValueError("Dataset 语义目标不一致")
            if kind == "field_family_semantics":
                digest_value(entity_id)
            if kind.endswith("_semantics") and not entity_id:
                raise ValueError("缺少语义实体")
            key = KnowledgeKey(**self.catalog.profile_identity(), **scope, dataset_id=dataset_id,
                               category_id=category_id, kind=kind, entity_id=entity_id or "default")
        else:
            if ((dataset_id is None) == (category_id is None) or entity_id is not None
                    or category_id is not None and direction_id is not None):
                raise ValueError("请选择唯一知识目标")
            if category_id is not None:
                partition = self.catalog.category_partition(**scope, category_id=category_id)
                kind = "category_taxonomy"
            else:
                partition = self.catalog.field_partition(**scope, dataset_id=dataset_id)
                kind = "research_direction" if direction_id is not None else "dataset_taxonomy"
            key = KnowledgeKey.from_evidence(partition["evidence"], kind, direction_id or "default")
        if sha256 is not None:
            if view != "versions" or offset or limit != 25:
                raise ValueError("历史详情不可附加分页参数")
            saved = self.repository.version(key, digest_value(sha256))
            if saved["status"] != "AVAILABLE":
                raise CatalogVersionChanged("知识版本缺失")
            evidence = saved["record"]["evidence"]
            members = self.catalog.read_verified_catalog(evidence)
            if kind in ("field_semantics", "dataset_semantics") and not any(
                    r["id"] == key.entity_id for r in members):
                raise CatalogVersionChanged("原目录中没有此对象")
            return {**saved, "evidence_status": "VERIFIED_HISTORICAL"}
        if view == "versions":
            result = self.repository.history(key, offset=offset, limit=limit)
        elif view == "conflicts":
            result = self.repository.conflicts(key, offset=offset, limit=limit)
        else:
            raise ValueError("知识历史视图无效")
        for row in result["items"]:
            evidence = row.pop("catalog_evidence")
            try:
                row["evidence_status"] = self.catalog.verify_catalog_evidence(evidence)["status"]
            except (OSError, RuntimeError, ValueError, KeyError, TypeError):
                row["evidence_status"] = "UNAVAILABLE"
        return result
