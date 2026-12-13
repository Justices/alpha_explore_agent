"""Own exact field partition evidence reads and account/source identity."""
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.integrations.brain.catalog_evidence import ExactCatalogEvidence


class FieldPartitionReader:
    def __init__(self, repository, origin, maintenance):
        self.repository = repository
        self.origin = origin
        self.evidence = ExactCatalogEvidence(repository, maintenance)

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
        snapshot, digest, source = self.evidence.read(
            "get_datafields", params, query, refresh=refresh, pinned=pinned, retain=retain)
        rows = snapshot[query.rows_key]
        # Do not silently accept a row whose declared Dataset differs.
        for row in rows:
            owner = row.get("dataset")
            owner = owner.get("id") if isinstance(owner, dict) else owner
            if owner != dataset:
                raise PlatformError("field catalog dataset identity mismatch")
        result = {"rows": rows, "snapshot_sha256": digest,
                  "observed_at": snapshot["metadata"]["fetched_at"], "cache_status": source}
        result["evidence"] = {"kind": "field_catalog", "sha256": digest,
                              "account_namespace": snapshot["metadata"]["account_namespace"],
                              "origin": origin, "scope": {"region": region, "delay": delay,
                                                           "universe": universe},
                              "dataset_id": dataset, "retained": retain,
                              "observed_at": result["observed_at"]}
        return result

