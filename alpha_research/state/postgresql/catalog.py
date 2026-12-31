"""Current catalog projections. No transport, historical lookup or cache repair."""

from contextlib import contextmanager
from dataclasses import replace

from alpha_research.domain.catalog_storage import CatalogStorageError, CatalogVersion
from alpha_research.domain.operations.catalog import catalog_status, dataset_parent_sha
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


def _partition(session, key):
    if key.region is None:
        return session.account_id, None, {}
    params = (session.account_id, key.region, key.delay, key.universe)
    if key.kind == "datasets":
        parent = session.queries.one(
            sql.SCOPE, params,
        )
    else:
        parent = session.queries.one(
            sql.DATASET,
            (*params, key.dataset_id),
        )
    if parent is None:
        raise CatalogStorageError("CATALOG_PARENT_NOT_FOUND")
    if "dataset_key" in parent:
        parent = dict(scope_id=parent["scope_id"], dataset_key=parent["dataset_key"],
                      settings_at=parent["settings_at"], datasets_at=parent["datasets_at"],
                      source_consistent=parent["fields_parent_sha"] == dataset_parent_sha(parent))
    scope_id = parent.pop("scope_id")
    return parent.pop("dataset_key", scope_id), scope_id, parent


class CatalogQueries:
    def __init__(self, session):
        self._session = session

    def status(self, key):
        session = self._session
        catalog_id, scope_id, parent = _partition(session, key)
        facts = session.queries.one(
            sql.STATUS,
            (session.account_id, key.kind, catalog_id),
        )
        if facts is None:
            raise CatalogStorageError("CATALOG_NOT_FOUND")
        version = CatalogVersion(session.project_id, session.account_id, session.source_type,
                                 key, catalog_id, facts.pop("observed_at"), scope_id)
        return version, catalog_status(parent, version.observed_at, session.records.now())

    def document(self, key, *, choice=False):
        import json

        version, facts = self.status(key)
        if not facts["catalog_fresh" if choice else "catalog_snapshot_fresh"]:
            raise CatalogStorageError("CATALOG_NOT_CURRENT")
        row = self._session.catalog_row(version, sql.PARTITIONS[key.kind].document, (version.catalog_id,))
        if not row or not row["body"]:
            raise CatalogStorageError("CATALOG_NOT_OBSERVED")
        return version, json.loads(row["body"])

    def read_current(self, key, *, limit=100, offset=0):
        if type(limit) is not int or not 1 <= limit <= 1000 or type(offset) is not int or offset < 0:
            raise CatalogStorageError("INVALID_CATALOG_PAGE")
        version, facts = self.status(key)
        if not facts["complete"]:
            return {"version": version, **facts, "rows": None, "total": None}
        partition = sql.PARTITIONS[key.kind]
        queries = self._session.queries
        rows = queries.all(partition.page, (version.catalog_id, limit, offset))
        if rows:
            total = rows[0]["total_matches"]
            for row in rows:
                del row["total_matches"]
        elif offset:
            total = queries.one(partition.count, (version.catalog_id,))["n"]
        else:
            total = 0
        if key.kind == "settings":
            facts["parameters"] = queries.all(
                sql.SETTINGS, (version.account_id,),
            )
        return {"version": version, **facts, "rows": rows, "total": total}


class CatalogPublisher:
    def __init__(self, session):
        self._session = session

    def publish_catalog(self, version, document):
        require(self._session.login == "catalog_writer", "42501")
        if version.key != document.key:
            raise CatalogStorageError("CATALOG_BINDING_MISMATCH")
        self._session.check_binding(version)
        try:
            observed = publish_catalog(self._session.records, version, document)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            reject()
        return replace(version, observed_at=observed)
