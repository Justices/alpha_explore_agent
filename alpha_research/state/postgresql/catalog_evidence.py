"""Verify exact, previously consumed catalog inputs without consulting current rows."""

from uuid import UUID

from alpha_research.domain.operations.catalog import freeze_catalog_input, verify_catalog_input
from alpha_research.domain.operations.common import require
from .sql import catalog as sql


class CatalogInputReader:
    def __init__(self, session):
        self._session = session

    def read_input(self, evidence_id, owner, use):
        record = self._session.catalog_row(
            use.version,
            sql.READ_CATALOG_INPUT,
            (self._session.account_id, self._session.project_id, evidence_id,
             owner.kind, owner.owner_id, use.usage_key, owner.retention_key),
        )
        require(record is not None)
        members = self._session.queries.all(sql.READ_MEMBERS, (self._session.account_id, evidence_id))
        return verify_catalog_input(evidence_id, use, record, members)


class CatalogEvidence:
    def __init__(self, session):
        self._session = session
        self._reader = CatalogInputReader(session)

    def freeze_catalog_input(self, owner, use):
        require(self._session.login in ("catalog_evidence", "task_profile", "task_dispatcher"), "DATABASE_ACCESS_DENIED")
        version = use.version
        self._session.check_binding(version)
        eid = freeze_catalog_input(self._session.records, version.key.kind, version.catalog_id, version.observed_at,
                                   owner.kind, owner.owner_id, use.usage_key, owner.retention_key, use.members)
        # In particular, verify a replay against its original owner, scope and members.
        return self._reader.read_input(UUID(eid), owner, use)
