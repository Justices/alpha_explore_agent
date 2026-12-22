"""Catalog maintenance and consumption. External reads never hold a database lease."""

from contextlib import AbstractContextManager
from typing import Callable, Protocol

from alpha_research.domain.catalog_storage import (
    CatalogBinding, CatalogDocument, CatalogKey, CatalogStorageError, CatalogUse,
    CatalogVersion, EvidenceOwner, FrozenCatalog,
)


class CompleteCatalogSource(Protocol):
    def fetch_complete(self, key: CatalogKey, binding: CatalogBinding) -> CatalogDocument: ...


class CatalogStatus(Protocol):
    def status(self, key: CatalogKey) -> tuple[CatalogVersion, dict]: ...


class CatalogPublication(Protocol):
    def publish_catalog(self, version: CatalogVersion, document: CatalogDocument) -> CatalogVersion: ...


class CatalogInputs(Protocol):
    def freeze_catalog_input(self, owner: EvidenceOwner, use: CatalogUse) -> FrozenCatalog: ...


class CatalogMaintenance:
    def __init__(self, binding: CatalogBinding, *,
                 read: Callable[[], AbstractContextManager[CatalogStatus]],
                 write: Callable[[], AbstractContextManager[CatalogPublication]]):
        self.binding = binding
        self.read = read
        self.write = write

    def refresh(self, key: CatalogKey, source: CompleteCatalogSource):
        with self.read() as reader:
            version, facts = reader.status(key)
        if not facts.get("scope_fresh", True) or not facts.get("dataset_fresh", True):
            raise CatalogStorageError("CATALOG_PARENT_EXPIRED")
        document = source.fetch_complete(key, self.binding)
        with self.write() as publisher:
            committed = publisher.publish_catalog(version, document)
        return {"committed": True, "version": committed, "count": document.count}


def freeze_catalog_inputs(transaction: CatalogInputs, owner: EvidenceOwner, uses):
    """Caller can write the consuming plan in the same transaction before commit."""
    uses = tuple(uses)
    if not uses or len({use.usage_key for use in uses}) != len(uses):
        raise CatalogStorageError("INVALID_CATALOG_USAGES")
    frozen = {}
    for use in sorted(uses, key=CatalogUse.lock_order):
        frozen[use.usage_key] = transaction.freeze_catalog_input(owner, use)
    return tuple(frozen[use.usage_key] for use in uses)
