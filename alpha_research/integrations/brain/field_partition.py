"""Own exact field partition evidence reads and account/source identity."""
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery


class FieldPartitionReader:
    def __init__(self, repository, origin, maintenance):
        self.repository = repository
        self.origin = origin
        self.maintenance = maintenance

    def identity(self):
        account = self.repository.account_namespace()
        if not account:
            raise PlatformError("catalog account identity unavailable")
        return account, self.origin

    def read_partition(self, *, region, delay, universe, dataset, refresh=False, pinned=None, retain=False):
        """Read a verified Dataset partition after caller proves membership."""
        repository, origin = self.repository, self.origin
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
            maintain = self.maintenance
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
        result = {"rows": rows, "snapshot_sha256": digest,
                  "observed_at": snapshot["metadata"]["fetched_at"], "cache_status": source}
        if retain:
            # Recheck under the same lease before retaining the exact bytes.
            with repository.lease():
                current, measured, _ = repository.cached(path, query.expected, query.rows_key)
                if current is None or measured != digest:
                    raise PlatformError("field evidence changed before publication")
                _, archived = repository.archive(path)
                if archived != digest:
                    raise PlatformError("field evidence archive mismatch")
            result["evidence"] = {"kind": "field_catalog", "sha256": digest,
                                  "account_namespace": snapshot["metadata"]["account_namespace"],
                                  "origin": origin, "scope": {"region": region, "delay": delay,
                                                               "universe": universe},
                                  "dataset_id": dataset,
                                  "observed_at": result["observed_at"]}
        return result

