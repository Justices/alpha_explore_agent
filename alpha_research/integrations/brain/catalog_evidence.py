"""Read and optionally retain canonical catalog evidence through its existing owner."""
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery


class ExactCatalogEvidence:
    def __init__(self, repository, maintenance):
        self.repository = repository
        self.maintenance = maintenance

    def read(self, command, params, query, *, refresh=False, pinned=None, retain=False):
        repository = self.repository
        path = repository.path_for(query.relative)
        # Maintenance itself owns the shared catalog lease. Do not nest it.
        with repository.lease():
            snapshot, digest, _ = repository.cached(path, query.expected, query.rows_key)
        source = "research_snapshot"
        if snapshot is None or refresh:
            if self.maintenance is None:
                raise CatalogVersionChanged("本地目录尚未准备或已失效")
            if pinned is not None:
                if command == "get_datasets":
                    raise CatalogVersionChanged("Dataset 目录已失效，请重新查询分类概览")
                raise ValueError("字段目录快照已失效，请从首页重新查询")
            maintain = self.maintenance
            if refresh:
                maintain.pull(command, params)
            else:
                maintain.prepare(command, params)
            source = "catalog_prepared"
            with repository.lease():
                snapshot, digest, _ = repository.cached(path, query.expected, query.rows_key)
        if snapshot is None or digest is None:
            raise PlatformError("field catalog snapshot unavailable")
        if pinned is not None and pinned != digest:
            if command == "get_datasets":
                raise CatalogVersionChanged("Dataset 目录已变化，请重新查询分类概览")
            raise ValueError("字段目录快照已变化，请从首页重新查询")
        if retain:
            # Recheck under the same lease before retaining the exact bytes.
            with repository.lease():
                current, measured, _ = repository.cached(path, query.expected, query.rows_key)
                if current is None or measured != digest:
                    raise PlatformError("catalog evidence changed before publication")
                _, archived = repository.archive(path)
                if archived != digest:
                    raise PlatformError("catalog evidence archive mismatch")
        return snapshot, digest, source


def dataset_partition(snapshot, digest, source, scope, origin, *, retained):
    rows = snapshot["rows"]
    if len({row["id"] for row in rows}) != len(rows):
        raise PlatformError("duplicate Dataset in scope catalog")
    observed = snapshot["metadata"]["fetched_at"]
    return {"rows": sorted(rows, key=lambda row: row["id"]), "snapshot_sha256": digest,
            "scope": scope, "observed_at": observed, "cache_status": source,
            "evidence": {"kind": "dataset_scope_catalog",
                         "account_namespace": snapshot["metadata"]["account_namespace"],
                         "origin": origin, "scope": scope, "sha256": digest,
                         "retained": retained, "observed_at": observed}}


def read_verified_catalog(repository, origin, evidence):
    """One archive read validates identity, bytes, and membership."""
    from alpha_research.domain.catalog import dataset_category
    if evidence.get("origin") != origin or evidence.get("retained") is not True:
        raise ValueError("catalog evidence origin or retention mismatch")
    kind = evidence["kind"]
    if kind not in {"field_catalog", "dataset_catalog", "dataset_scope_catalog"}:
        raise ValueError("unsupported catalog evidence kind")
    params = dict(evidence["scope"])
    command = "get_datafields" if kind == "field_catalog" else "get_datasets"
    if kind == "field_catalog":
        params["dataset_id"] = evidence["dataset_id"]
    if kind == "dataset_scope_catalog" and any(evidence.get(k) is not None for k in ("category_id", "dataset_id")):
        raise ValueError("scope catalog cannot be filtered")
    query = CatalogQuery.create(command, params, origin)
    snapshot = repository.verified_archive(evidence["sha256"], query.expected, query.rows_key)
    metadata = snapshot["metadata"]
    if (metadata["account_namespace"] != evidence["account_namespace"]
            or metadata["fetched_at"] != evidence["observed_at"]):
        raise ValueError("archived catalog evidence identity mismatch")
    rows = snapshot[query.rows_key]
    if kind == "dataset_catalog":
        rows = [row for row in rows if dataset_category(row.get("category")) == evidence["category_id"]]
        if not rows:
            raise ValueError("archived category membership unavailable")
    if kind == "field_catalog":
        for row in rows:
            owner = row.get("dataset")
            if (owner.get("id") if isinstance(owner, dict) else owner) != evidence["dataset_id"]:
                raise ValueError("archived field membership mismatch")
    return sorted(rows, key=lambda row: row["id"])


class LocalProfileCatalog:
    """No transport, credentials, maintenance fallback, or mutable runtime."""

    def __init__(self, repository, origin):
        self.repository, self.origin = repository, origin

    @classmethod
    def for_account(cls, root, account, origin):
        from alpha_research.integrations.brain.runtime.catalog_snapshots import CatalogSnapshotRepository
        from alpha_research.state.catalog_identity import existing_namespace

        class ExistingIdentity:
            def namespace(self, path):
                return existing_namespace(path, account)

        return cls(CatalogSnapshotRepository(root, ExistingIdentity()), origin)

    def identity(self):
        return self.repository.account_namespace(), self.origin

    def current(self, scope, *, retain=False, pinned=None):
        query = CatalogQuery.create("get_datasets", scope, self.origin)
        snapshot, digest, source = ExactCatalogEvidence(self.repository, None).read(
            "get_datasets", scope, query, pinned=pinned, retain=retain)
        return dataset_partition(snapshot, digest, source, scope, self.origin, retained=retain)

    def read_verified_catalog(self, evidence):
        return read_verified_catalog(self.repository, self.origin, evidence)

    def fields(self, scope, dataset_id, *, retain=False, pinned=None):
        from alpha_research.integrations.brain.field_partition import FieldPartitionReader
        partition = FieldPartitionReader(self.repository, self.origin, None).read_partition(
            **scope, dataset=dataset_id, retain=retain, pinned=pinned)
        return {**partition, "scope": scope, "rows": sorted(partition["rows"], key=lambda row: row["id"])}
