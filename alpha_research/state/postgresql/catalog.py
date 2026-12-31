"""Current catalog projections. No transport, historical lookup or cache repair."""

from contextlib import contextmanager
from dataclasses import replace
from operator import itemgetter
from uuid import UUID

from alpha_research.domain.catalog_storage import CatalogStorageError, CatalogVersion
from alpha_research.domain.operations.catalog import (
    SCOPE, catalog_observation, catalog_status, project_catalog_page, scope_options,
)
from alpha_research.domain.operations.catalog_publish import publish_catalog
from alpha_research.domain.operations.common import reject, require
from .sql import catalog as sql


@contextmanager
def catalog_reader(database):
    with database.transaction(readonly=True) as session:
        yield CatalogQueries(session)


@contextmanager
def catalog_writer(database):
    with database.transaction(readonly=False) as session:
        yield CatalogPublisher(session)


def _partition_keys(version):
    if version.scope_id is None:
        return (version.account_id,)
    return version.account_id, version.catalog_id


class CatalogQueries:
    def __init__(self, session):
        self._session = session

    def status(self, key):
        session = self._session
        owner, scope, observed, parent = catalog_observation(session.records, key)
        version = CatalogVersion(session.project_id, session.account_id, session.source_type,
                                 key, UUID(owner), observed, UUID(scope) if scope is not None else None)
        return version, catalog_status(parent, observed, session.records.now())

    def document(self, key, *, choice=False):
        import json

        version, facts = self.status(key)
        if not facts["catalog_fresh" if choice else "catalog_snapshot_fresh"]:
            raise CatalogStorageError("CATALOG_NOT_CURRENT")
        row = self._session.catalog_row(version, sql.DOCUMENTS[key.kind], _partition_keys(version))
        if not row or not row["body"]:
            raise CatalogStorageError("CATALOG_NOT_OBSERVED")
        return version, json.loads(row["body"])

    def read_current(self, key, *, limit=100, offset=0):
        if type(limit) is not int or not 1 <= limit <= 1000 or type(offset) is not int or offset < 0:
            raise CatalogStorageError("INVALID_CATALOG_PAGE")
        version, facts = self.status(key)
        if not facts["complete"]:
            return {"version": version, **facts, "rows": None, "total": None}
        queries = self._session.queries
        if key.kind == "settings":
            parameters = queries.all(sql.SETTINGS, (version.account_id,))
            scopes = sorted(scope_options(self._session.records, parameters), key=itemgetter(*SCOPE))
            rows = [dict(scope_id=UUID(s["scope_id"]), neutralizations=s["neutralizations"],
                         **{k: s[k] for k in SCOPE}) for s in scopes[offset:offset + limit]]
            return {"version": version, **facts, "rows": rows, "total": len(scopes), "parameters": parameters}
        partition = sql.PARTITIONS[key.kind]
        keys = _partition_keys(version)
        rows = queries.all(partition.page, (*keys, limit, offset))
        if rows:
            total = rows[0]["total_matches"]
            for row in rows:
                del row["total_matches"]
        elif offset:
            total = queries.one(partition.count, keys)["n"]
        else:
            total = 0
        return {"version": version, **facts, "rows": project_catalog_page(key.kind, rows), "total": total}


class CatalogPublisher:
    def __init__(self, session):
        self._session = session

    def publish_catalog(self, version, document):
        require(self._session.login == "catalog_writer", "DATABASE_ACCESS_DENIED")
        if version.key != document.key:
            raise CatalogStorageError("CATALOG_BINDING_MISMATCH")
        self._session.check_binding(version)
        try:
            observed = publish_catalog(self._session.records, version, document)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            reject()
        return replace(version, observed_at=observed)
