"""Account-bound profile catalog facade over the shared read/retention owners."""
from alpha_research.integrations.brain.catalog_evidence import (
    ExactCatalogEvidence, dataset_partition, read_verified_catalog,
)
from alpha_research.integrations.brain.field_partition import FieldPartitionReader
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.integrations.brain.runtime.catalog_snapshots import CatalogSnapshotRepository
from alpha_research.state.catalog_identity import existing_namespace


class LocalProfileCatalog:
    """No transport, credentials, maintenance fallback, or mutable runtime."""

    def __init__(self, repository, origin):
        self.repository, self.origin = repository, origin

    @classmethod
    def for_account(cls, root, account, origin):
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
        partition = FieldPartitionReader(self.repository, self.origin, None).read_partition(
            **scope, dataset=dataset_id, retain=retain, pinned=pinned)
        return {**partition, "scope": scope, "rows": sorted(partition["rows"], key=lambda row: row["id"])}
