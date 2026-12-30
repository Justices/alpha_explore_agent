"""Catalog maintenance. External reads never hold a database lease."""

from contextlib import AbstractContextManager
from typing import Callable, Protocol

from alpha_research.domain.catalog_storage import (
    CatalogBinding, CatalogDocument, CatalogKey, CatalogStorageError, CatalogVersion,
)


class CompleteCatalogSource(Protocol):
    def fetch_complete(self, key: CatalogKey, binding: CatalogBinding) -> CatalogDocument: ...


class CatalogStatus(Protocol):
    def status(self, key: CatalogKey) -> tuple[CatalogVersion, dict]: ...


class CatalogPublication(Protocol):
    def publish_catalog(self, version: CatalogVersion, document: CatalogDocument) -> CatalogVersion: ...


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
