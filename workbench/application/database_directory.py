"""Account-scoped catalog views. GET reads current data unless refresh is explicit."""

from collections import defaultdict

from alpha_research.application.queries.dataset_profiles import dataset_profile
from workbench.application.database_diagnostics import DiagnosticViews
from alpha_research.domain.catalog import CatalogVersionChanged, dataset_category
from alpha_research.domain.catalog_storage import CatalogKey, CatalogStorageError
from alpha_research.domain.field_filters import FIELD_FILTER_KEYS
from alpha_research.integrations.brain.catalog_discovery import FieldCatalogQuery
from alpha_research.integrations.brain.catalog_evidence import dataset_partition
from workbench.application.intelligence import WorkbenchIntelligence
from alpha_research.state.fingerprint import fingerprint_json
from workbench.application.database_views import DatabaseViews, page


def _merge_datasets(rows, categories, member, items, category=None):
    for item in items:
        value = item.get("category") or {}
        value = value if isinstance(value, dict) else {"id": value}
        key = value.get("id")
        if key:
            categories[key] = value.get("name") or key
        if category and category not in (key, value.get("name")):
            continue
        row = rows.setdefault(item["id"], {**item, "categories": [], "universes": [],
                              "field_count": item.get("fieldCount"), "alpha_count": item.get("alphaCount")})
        row["universes"].append(member)
        if key and key not in row["categories"]:
            row["categories"].append(key)


def _target(rows, dataset_id):
    target = next((row for row in rows if row["id"] == dataset_id), None)
    if not target:
        raise ValueError("当前范围没有该 Dataset")
    return target


class DatabaseDirectory:
    def __init__(self, workspace, credentials, *, native_filter=None):
        self.workspace = workspace
        self.credentials = credentials
        self.db = workspace.database
        self.native_filter = native_filter

    def identity(self):
        return self.db.identity()

    def intelligence(self, *, publish=False):
        return WorkbenchIntelligence(self, self.db.knowledge(publish=publish))

    def profile_identity(self):
        account, origin = self.identity()
        return dict(account_namespace=account, origin=origin)

    def read_verified_catalog(self, evidence):
        return self.db.knowledge().verified(evidence)

    def verify_catalog_evidence(self, evidence):
        self.read_verified_catalog(evidence)
        return {"status": "VERIFIED_HISTORICAL", "sha256": evidence["sha256"]}

    def scope_dataset_partition(self, *, region, delay, universe, refresh=False, retain=False, pinned=None):
        scope = dict(region=region, delay=delay, universe=universe)
        doc = self.document(CatalogKey("datasets", **scope), refresh)
        digest = fingerprint_json(doc)
        if pinned and pinned != digest:
            raise CatalogVersionChanged("Dataset 目录已变化")
        return dataset_partition(doc, digest, "postgresql", scope, self.identity()[1], retained=retain)

    def category_partition(self, *, region, delay, universe, category_id, refresh=False, retain=False):
        part = self.scope_dataset_partition(region=region, delay=delay, universe=universe, refresh=refresh, retain=retain)
        part["rows"] = [r for r in part["rows"] if dataset_category(r.get("category")) == category_id]
        if not part["rows"]:
            raise ValueError("无效的 Category")
        part["evidence"].update(kind="dataset_catalog", category_id=category_id)
        return part

    def field_partition(self, *, region, delay, universe, dataset_id, refresh=False, retain=False):
        scope = dict(region=region, delay=delay, universe=universe)
        parent = CatalogKey("datasets", **scope)
        key = CatalogKey("fields", **scope, dataset_id=dataset_id)
        expected = None
        if refresh:
            # Validate the selected parent before asking BRAIN to refresh fields.
            previous = self.document(parent, True)
            _target(previous["rows"], dataset_id)
            expected = fingerprint_json(previous)
            self._refresh(key)
        try:
            (_, doc), (_, fields) = self.db.catalog_documents(parent, key)
        except CatalogStorageError as exc:
            if exc.code == "CATALOG_PARENT_NOT_FOUND":
                raise ValueError("当前范围没有该 Dataset") from None
            raise
        digest = fingerprint_json(doc)
        if expected and expected != digest:
            raise CatalogVersionChanged("Dataset 目录已变化")
        datasets = dataset_partition(doc, digest, "postgresql", scope, self.identity()[1], retained=retain)
        target = _target(datasets["rows"], dataset_id)
        rows, categories = {}, {}
        _merge_datasets(rows, categories, universe, doc["rows"])
        part = self._field_snapshot(fields)
        evidence = dict(self.profile_identity(), kind="field_catalog", scope=scope, dataset_id=dataset_id,
                        sha256=part["snapshot_sha256"], retained=retain, observed_at=part["observed_at"])
        return dict(part, evidence=evidence, scope=scope, dataset=target, dataset_evidence=datasets["evidence"],
                    datasets=[rows[k] for k in sorted(rows)],
                    categories=[{"id": k, "name": v} for k, v in sorted(categories.items())])

    def _refresh(self, key):
        if self.credentials is None and not self.workspace.configured_credentials_available():
            raise ValueError("请先设置 BRAIN 凭证")
        self.workspace.open(self.credentials).catalog.refresh(key)

    def document(self, key, refresh):
        if refresh:
            self._refresh(key)
        return self.db.catalog(key)[1]

    def settings(self, refresh=False):
        doc = self.document(CatalogKey("settings"), refresh)
        scopes = defaultdict(set)
        for row in doc["instrument_options"]:
            if row["InstrumentType"] == "EQUITY":
                scopes[row["Region"], row["Delay"]].update(row["Universe"])
        return {"source": "BRAIN", "observed_at": doc["metadata"]["fetched_at"], "cache_status": "postgresql",
                "native_field_filter": self.native_filter is not None,
                "scopes": [{"region": r, "delay": d, "universes": sorted(values)}
                           for (r, d), values in sorted(scopes.items())]}

    def datasets(self, region, delay, universe=None, category=None, refresh=False):
        universes = [universe] if universe else [
            u for s in self.settings()["scopes"] if s["region"] == region and s["delay"] == delay for u in s["universes"]]
        if not universes:
            raise ValueError("当前范围没有已验证的 Universe")
        rows, categories, missing, observed = {}, {}, [], []
        versions = {}
        for member in universes:
            try:
                doc = self.document(CatalogKey("datasets", region, delay, member), refresh)
            except CatalogStorageError as error:
                if error.code != "CATALOG_NOT_CURRENT":
                    raise
                missing.append(member)
                continue
            versions[member] = fingerprint_json(doc)
            observed.append(doc["metadata"]["fetched_at"])
            _merge_datasets(rows, categories, member, doc["rows"], category)
        return {"source": "BRAIN", "region": region, "delay": delay, "universe": universe,
                "missing_universes": missing, "complete": not missing, "cache_status": "postgresql",
                "count_is_partial": bool(missing), "snapshot_sha256": versions.get(universe),
                "catalog_version": fingerprint_json([region, delay, universe, category, versions, sorted(missing)]),
                "catalog_count": len(rows),
                "uncategorized_count": sum(not r["categories"] for r in rows.values()),
                "observed_at": min(observed, default=None),
                "categories": [{"id": k, "name": v} for k, v in sorted(categories.items())],
                "datasets": [rows[k] for k in sorted(rows)]}

    def read_partition(self, *, region, delay, universe, dataset, refresh=False, pinned=None):
        doc = self.document(CatalogKey("fields", region, delay, universe, dataset), refresh)
        return self._field_snapshot(doc, pinned=pinned)

    @staticmethod
    def _field_snapshot(doc, *, pinned=None):
        digest = fingerprint_json(doc)
        if pinned and digest != pinned:
            raise CatalogVersionChanged("字段版本已变化，请从首页重新查询")
        return {"rows": doc["fields"], "snapshot_sha256": digest, "observed_at": doc["metadata"]["fetched_at"],
                "cache_status": "postgresql"}

    def query(self, path, params, *, for_admission=False):
        refresh = params.get("refresh") == "1"
        if path == "/api/catalog/settings":
            return self.settings(refresh)
        scope = {k: params.get(k) or None for k in ("region", "universe")}
        scope["delay"] = int(params.get("delay", 1))
        category = params.get("category") or None
        dataset = params.get("dataset_id") or None
        filters = {k: params[k] for k in FIELD_FILTER_KEYS if k in params}
        if path == "/api/catalog/datasets":
            result = self.datasets(**scope, category=category, refresh=refresh)
            if params.get("include_ids") == "1":
                result["dataset_ids"] = [row["id"] for row in result["datasets"]]
            if "page" in params:
                # page() consumes descending input. The directory is keyed in ascending ID order.
                result.update(page(reversed(result["datasets"]), params))
                result["datasets"] = result["items"]
            return result
        if path == "/api/catalog/fields":
            result = FieldCatalogQuery(self, self.datasets, native_filter=self.native_filter).query(
                **scope, dataset_id=dataset, category=category, filters=filters, q=params.get("q", ""),
                field_type=params.get("field_type") or None, cursor=params.get("cursor") or None, refresh=refresh,
                page_size=int(params.get("page_size", 25)), filter_source=params.get("filter_source", "snapshot"))
            if params.get("profile") == "1" and result["items"]:
                partition = self.field_partition(**scope, dataset_id=result["partition_dataset_id"])
                if partition["snapshot_sha256"] != result["snapshot_sha256"]:
                    raise CatalogVersionChanged("字段目录已变化，请重新查询画像")
                diagnostics = DiagnosticViews(self.db, partition, arguments=getattr(self.workspace, "arguments", ()))
                result["items"] = diagnostics.profile_items(result["items"])
            return result
        views = DatabaseViews(self.db)
        kind = params.get("kind", "scopes")
        if path == "/api/data-profiles":
            if kind not in ("scopes", "datasets", "fields", "diagnostic_gaps"):
                raise ValueError("不支持的画像查询")
            directory = views.browse("scopes", params if kind == "scopes" else {"page_size": 1},
                                     sort="updated_at")
            scopes = directory["scopes"]
            if not scope["region"] and not scope["universe"] and scopes:
                scope = {key: scopes[0][key] for key in scope}
            base = dict(source="LOCAL_CACHE_ONLY", storage="postgresql", kind=kind, scope=scope, scopes=scopes,
                        scope_scan_limited=False, dataset_id=dataset)
            if kind in ("fields", "diagnostic_gaps"):
                cached = views.browse("datasets", {"page_size": 1}, ref=dataset, scope=scope,
                                      cached=True, sort="updated_at")
                if cached["items"]:
                    dataset = cached["items"][0]["id"]
                    base["dataset_id"] = dataset
                    diagnostics = DiagnosticViews(self.db, self.field_partition(**scope, dataset_id=dataset),
                                                  arguments=getattr(self.workspace, "arguments", ()))
                    if kind == "diagnostic_gaps":
                        return diagnostics.gaps(params["field_id"], params["target_sha256"], params["requested"],
                                                for_admission=for_admission)
                    return dict(base, **diagnostics.fields(params, filters))
                if kind == "diagnostic_gaps":
                    raise CatalogVersionChanged("请先刷新字段目录")
                return dict(base, status="EMPTY", **page([], params))
            if kind == "datasets":
                directory = views.browse("datasets", params, ref=dataset, scope=scope, sort="updated_at")
            return {**base, "status": "CACHED" if directory["total"] else "EMPTY", **directory}
        service = self.intelligence()
        args = dict(params, **scope)
        for name in ("offset", "limit", "page", "page_size"):
            if name in args:
                args[name] = int(args[name])
        if path == "/api/data-profiles/graph":
            return service.graph.query(**args)
        if path == "/api/intelligence/history":
            return service.history(**args)
        if path == "/api/research-intelligence/assets":
            return service.assets(**args)
        if path == "/api/research-intelligence/directions":
            return service.direction(**args)
        if path == "/api/data-profiles/members":
            return service.field_member_page(**args)
        if path != "/api/data-profiles/structure":
            raise LookupError(path)
        args.pop("kind", None)
        args.pop("refresh", None)
        if kind == "categories":
            return service.category_structure(refresh=refresh, **args)
        if kind == "scope_members":
            return service.scope_member_page(member_filter=args.pop("filter", "all"), **args)
        if kind == "dataset":
            return service.data.dataset(refresh=refresh, **args)
        if kind == "dataset_profile":
            part = self.scope_dataset_partition(**scope)
            return dict(status="CURRENT", **dataset_profile(service.repository, part["evidence"], part["rows"], dataset))
        if kind == "family_members":
            part = self.field_partition(**scope, dataset_id=dataset)
            diagnostics = DiagnosticViews(self.db, part)
            return diagnostics.members.family(
                args["family_id"], args["taxonomy_sha256"], page=args.get("page", 1),
                page_size=args.get("page_size", 25), q=args.get("q", ""), read_profile=diagnostics.saved)
        raise ValueError("无效的画像查询")
