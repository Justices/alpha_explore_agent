"""Shared read-only platform foundation; independent of Workbench and research workflows."""
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.domain.platform_failures import CatalogRateLimitError
from alpha_research.integrations.brain.catalog_error_codes import classify_catalog_failure
from alpha_research.integrations.brain.catalog_discovery import (
    FieldCatalogQuery, dataset_category, category_matches,
)
from alpha_research.integrations.brain.catalog_choice_cache import CatalogChoiceCache, CATALOG_TTL, _digest
from alpha_research.integrations.brain.field_partition import FieldPartitionReader
from alpha_research.integrations.brain.catalog_evidence import ExactCatalogEvidence
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery


class PlatformCatalog:
    """Read-only catalog facade; delegate cache and partition ownership."""

    def __init__(self, service):
        self.service = service
        self.cache = CatalogChoiceCache(service)
        self.root = self.cache.root
        self.lock = self.cache.lock

    def _field_reader(self):
        runtime = self.service.catalog
        return FieldPartitionReader(runtime.snapshots, runtime.transport.client.base_url,
                                    self.service.catalog_maintenance)

    def settings(self, refresh=False):
        def load(runtime):
            result = runtime.setting_options()
            scopes = {}
            if not isinstance(result, dict) or not isinstance(result.get("instrument_options"), list):
                raise PlatformError("invalid platform settings envelope")
            for row in result["instrument_options"]:
                if not isinstance(row, dict):
                    raise PlatformError("invalid platform settings row")
                if row.get("InstrumentType") != "EQUITY":
                    continue
                region, delay, universes = row.get("Region"), row.get("Delay"), row.get("Universe")
                if (not isinstance(region, str) or not region or type(delay) is not int
                        or delay not in (0, 1) or not isinstance(universes, list)
                        or any(not isinstance(v, str) or not v for v in universes)):
                    raise PlatformError("invalid platform settings")
                scopes.setdefault((region, delay), set()).update(universes)
            if not scopes:
                raise PlatformError("no supported EQUITY scope")
            return [{"region": region, "delay": delay, "universes": sorted(universes)}
                    for (region, delay), universes in sorted(scopes.items())]
        rows, observed, cache_status = self.cache.read(("settings",), load, refresh)
        return {"source": "BRAIN", "observed_at": observed,
                "cache_status": cache_status, "scopes": rows}

    def _prepare(self, command, params, label):
        """Fill a missing/invalid snapshot without leaking upstream error text."""
        try:
            return self.service.catalog_maintenance.prepare(command, params)
        except CatalogRateLimitError:
            raise
        except (OSError, RuntimeError, ValueError) as exc:
            reason = classify_catalog_failure(exc)
            raise ValueError(f"自动准备{label}失败（{reason}），请稍后重试") from exc

    def datasets(self, region, delay=1, universe=None, category=None, refresh=False):
        if not isinstance(region, str) or not region or type(delay) is not int or delay not in (0, 1):
            raise ValueError("数据目录需要平台有效 Region 与 Delay")
        scopes = self.settings()["scopes"]
        universes = sorted({v for row in scopes if row["region"] == region and row["delay"] == delay
                            for v in row["universes"]})
        if not universes or (universe is not None and universe not in universes):
            raise ValueError("Region / Universe 不属于平台有效范围")
        requested = [universe] if universe is not None else universes
        datasets, categories, times, cache_sources, uncategorized = {}, {}, [], [], set()
        missing = []
        for current in requested:
            def load(runtime, current=current):
                params = {"region": region, "delay": delay, "universe": current}
                if refresh:
                    return self.service.catalog_maintenance.pull("get_datasets", params)
                return self._prepare("get_datasets", params,
                                     f"{region}/D{delay}/{current} 数据集目录")
            rows, observed, cache_status = self.cache.read(("datasets", region, delay, current), load, refresh)
            cache_sources.append(cache_status)
            if cache_status == "choice_cache":
                missing.append(current)
            if rows is None:
                missing.append(current)
                continue
            times.append(observed)
            for row in rows:
                value = row.get("category")
                key = dataset_category(value)
                # Workbench discovery must remain bounded by the paginated
                # Dataset catalog. Do not issue one detail request per Dataset
                # merely to decorate the selector; the research workflow performs
                # exact detail verification when it actually needs that evidence.
                label = value.get("name") if isinstance(value, dict) else key
                if not isinstance(key, str) or not key:
                    uncategorized.add(row["id"])
                if isinstance(key, str) and key:
                    categories.setdefault(key, label if isinstance(label, str) and label else key)
                if category is not None and not category_matches(value, category):
                    continue
                item = datasets.setdefault(row["id"], {"id": row["id"], "name": row.get("name") or row["id"],
                                                       "categories": set(), "universes": set()})
                item["universes"].add(current)
                if universe is not None:
                    item.update(description=row.get("description"), field_count=row.get("fieldCount"),
                                coverage=row.get("coverage"), alpha_count=row.get("alphaCount"),
                                observed_at=observed)
                if isinstance(key, str) and key:
                    item["categories"].add(key)
        if not missing and category is not None and category not in categories and category not in categories.values():
            raise ValueError("Category 不属于当前平台数据目录")
        distinct_sources = set(cache_sources)
        cache_status = (next(iter(distinct_sources)) if len(distinct_sources) == 1
                        else "mixed")
        return {"source": "BRAIN", "observed_at": min(times) if times else None,
                "complete": not missing, "missing_universes": missing,
                "cache_status": cache_status,
                "cache_hits": sum(source in {"file_cache", "research_snapshot", "choice_cache"} for source in cache_sources),
                "cache_misses": sum(source == "brain_api" for source in cache_sources),
                "region": region, "delay": delay, "universe": universe,
                "uncategorized_count": len(uncategorized),
                "categories": [{"id": key, "name": label} for key, label in sorted(categories.items())],
                "datasets": [{**item, "categories": sorted(item["categories"]), "universes": sorted(item["universes"])}
                             for item in sorted(datasets.values(), key=lambda row: row["id"])]}

    def _native_field_matches(self, scope, dataset, filters, *, refresh=False):
        """Cache filtered platform rows separately; never publish a partial research catalog."""
        query = CatalogQuery.create("get_datafields", {**scope, "dataset_id": dataset},
                                    self.service.catalog.transport.client.base_url)
        params = {**query.parameters, **filters}
        key = ("field-filter", scope["region"], scope["delay"], scope["universe"], dataset,
               _digest(params))
        return self.cache.read(key, lambda runtime: runtime.transport.paginate(query.endpoint, params),
                               refresh)

    def fields(self, **params):
        return FieldCatalogQuery(self._field_reader(), self.datasets,
                                 native_filter=self._native_field_matches).query(**params)

    def field_partition(self, *, region, delay, universe, dataset_id, refresh=False, retain=False):
        """Internal full-partition evidence for independent data intelligence."""
        result = self.datasets(region, delay, universe, refresh=refresh)
        if not result["complete"]:
            raise PlatformError("dataset catalog incomplete")
        dataset = next((row for row in result["datasets"] if row["id"] == dataset_id), None)
        if dataset is None:
            raise ValueError("Dataset 不属于当前范围")
        directory = self.scope_dataset_partition(region=region, delay=delay, universe=universe,
                                                 refresh=refresh, retain=retain)
        native = next((row for row in directory["rows"] if row["id"] == dataset_id), None)
        if native is None:
            raise PlatformError("Dataset membership changed before evidence read")
        evidence = self._field_reader().read_partition(
            region=region, delay=delay, universe=universe, dataset=dataset_id, refresh=refresh, retain=retain)
        return {**evidence, "dataset": native, "dataset_evidence": directory["evidence"],
                "datasets": result["datasets"],
                "categories": result["categories"], "scope": {"region": region, "delay": delay,
                                                               "universe": universe}}

    def scope_dataset_partition(self, *, region, delay, universe, refresh=False, retain=False):
        """Retain the exact full scope archive, including uncategorized rows."""
        runtime = self.service.catalog
        origin = runtime.transport.client.base_url
        scope = {"region": region, "delay": delay, "universe": universe}
        query = CatalogQuery.create("get_datasets", scope, origin)
        snapshot, digest, source = ExactCatalogEvidence(
            runtime.snapshots, self.service.catalog_maintenance).read(
                "get_datasets", scope, query, refresh=refresh, retain=retain)
        rows = snapshot[query.rows_key]
        if len({row["id"] for row in rows}) != len(rows):
            raise PlatformError("duplicate Dataset in scope catalog")
        observed = snapshot["metadata"]["fetched_at"]
        return {"rows": sorted(rows, key=lambda row: row["id"]), "snapshot_sha256": digest,
                "scope": scope, "observed_at": observed, "cache_status": source,
                "evidence": {"kind": "dataset_scope_catalog",
                             "account_namespace": snapshot["metadata"]["account_namespace"],
                             "origin": origin, "scope": scope, "sha256": digest,
                             "retained": retain, "observed_at": observed}}

    def category_partition(self, *, region, delay, universe, category_id, refresh=False, retain=False):
        """Prove native Category membership from the exact Dataset directory."""
        directory = self.datasets(region, delay, universe, refresh=refresh)
        if not directory["complete"] or not any(row["id"] == category_id for row in directory["categories"]):
            raise ValueError("Category 不属于当前范围")
        runtime = self.service.catalog
        origin = runtime.transport.client.base_url
        scope = {"region": region, "delay": delay, "universe": universe}
        query = CatalogQuery.create("get_datasets", scope, origin)
        snapshot, digest, source = ExactCatalogEvidence(
            runtime.snapshots, self.service.catalog_maintenance).read(
                "get_datasets", scope, query, retain=retain)
        # Recheck exact membership after any concurrent refresh.
        rows = [row for row in snapshot["rows"] if dataset_category(row.get("category")) == category_id]
        if not rows:
            raise PlatformError("category membership changed before evidence read")
        observed = snapshot["metadata"]["fetched_at"]
        return {"rows": rows, "snapshot_sha256": digest, "cache_status": source,
                "observed_at": observed, "scope": scope,
                "evidence": {"kind": "dataset_catalog", "account_namespace": snapshot["metadata"]["account_namespace"],
                             "origin": origin, "scope": scope, "category_id": category_id,
                             "sha256": digest, "retained": retain, "observed_at": observed}}

    def feedback_identity(self):
        """Map two account namespaces using their existing authoritative keys."""
        memory = self.service.identity.namespace()
        catalog = self.service.snapshots.account_namespace()
        if not memory or not catalog:
            raise ValueError("feedback account identity unavailable")
        return {"memory_account_namespace": memory, "catalog_account_namespace": catalog,
                "origin": self.service.client.base_url}

    def historical_field_partition(self, run_root, *, region, delay, universe, dataset_id):
        """Resolve the already archived research pin only; never fetch latest."""
        runtime = self.service.catalog
        origin = runtime.transport.client.base_url
        scope = {"region": region, "delay": delay, "universe": universe}
        query = CatalogQuery.create("get_datafields", {**scope, "dataset_id": dataset_id}, origin)
        with runtime.snapshots.lease():
            pinned = runtime.snapshots.referenced(run_root, query.relative, query.expected,
                                                  query.rows_key, historical=True)
        if pinned is None:
            raise ValueError("historical field evidence is unavailable")
        snapshot, _, digest = pinned
        metadata = snapshot["metadata"]
        return {"rows": snapshot[query.rows_key], "snapshot_sha256": digest,
                "evidence": {"kind": "field_catalog", "scope": scope, "dataset_id": dataset_id,
                             "account_namespace": metadata["account_namespace"], "origin": origin,
                             "sha256": digest, "observed_at": metadata["fetched_at"], "retained": True}}

    def verify_catalog_evidence(self, evidence):
        """Verify historical source identity and bytes; never refresh or admit work."""
        runtime = self.service.catalog
        origin = runtime.transport.client.base_url
        if evidence.get("origin") != origin or evidence.get("retained") is not True:
            raise ValueError("catalog evidence origin or retention mismatch")
        kind = evidence["kind"]
        if kind not in {"field_catalog", "dataset_catalog", "dataset_scope_catalog"}:
            raise ValueError("unsupported catalog evidence kind")
        params = dict(evidence["scope"])
        command = "get_datafields" if kind == "field_catalog" else "get_datasets"
        if kind == "field_catalog":
            params["dataset_id"] = evidence["dataset_id"]
        query = CatalogQuery.create(command, params, origin)
        snapshot = runtime.snapshots.verified_archive(evidence["sha256"], query.expected, query.rows_key)
        metadata = snapshot["metadata"]
        if (metadata["account_namespace"] != evidence["account_namespace"]
                or metadata["fetched_at"] != evidence["observed_at"]):
            raise ValueError("archived catalog evidence identity mismatch")
        rows = snapshot[query.rows_key]
        if kind == "dataset_catalog" and not any(
                dataset_category(row.get("category")) == evidence["category_id"] for row in rows):
            raise ValueError("archived category membership unavailable")
        if kind == "field_catalog":
            for row in rows:
                owner = row.get("dataset")
                if (owner.get("id") if isinstance(owner, dict) else owner) != evidence["dataset_id"]:
                    raise ValueError("archived field membership mismatch")
        return {"status": "VERIFIED_HISTORICAL", "sha256": evidence["sha256"]}

    def read_verified_catalog(self, evidence):
        """Return archived rows after the same identity and membership checks."""
        self.verify_catalog_evidence(evidence)
        runtime = self.service.catalog
        params = dict(evidence["scope"])
        if evidence["kind"] == "field_catalog":
            params["dataset_id"] = evidence["dataset_id"]
        command = "get_datafields" if evidence["kind"] == "field_catalog" else "get_datasets"
        query = CatalogQuery.create(command, params, evidence["origin"])
        snapshot = runtime.snapshots.verified_archive(evidence["sha256"], query.expected, query.rows_key)
        rows = snapshot[query.rows_key]
        if evidence["kind"] == "dataset_catalog":
            rows = [row for row in rows if dataset_category(row.get("category")) == evidence["category_id"]]
        return sorted(rows, key=lambda row: row["id"])

    def pull_fields(self, region, delay, universe, dataset_ids):
        if (not isinstance(dataset_ids, list) or not dataset_ids
                or any(not isinstance(value, str) or not value for value in dataset_ids)
                or len(set(dataset_ids)) != len(dataset_ids)):
            raise ValueError("请选择至少一个 Dataset")
        result = self.datasets(region, delay, universe)
        if not result["complete"]:
            raise ValueError("Dataset 目录自动准备未完成，请重试")
        rows = {row["id"]: row for row in result["datasets"]}
        if any(dataset not in rows for dataset in dataset_ids):
            raise ValueError("Dataset 不属于当前范围")
        with self.lock:
            output = []
            for dataset in dataset_ids:
                self.service.catalog_maintenance.prepare("get_dataset_details", {"dataset_id": dataset})
                for current in rows[dataset]["universes"]:
                    fields = self.service.catalog_maintenance.prepare("get_datafields", {"region": region,
                        "delay": delay, "universe": current, "dataset_id": dataset})
                    output.append({"dataset_id": dataset, "universe": current,
                                   "field_count": len(fields)})
            return {"items": output}

    def pull_operators(self):
        with self.lock:
            return {"operator_count": len(self.service.catalog_maintenance.prepare("get_operators", {}))}
