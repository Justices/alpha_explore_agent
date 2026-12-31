"""Isolated authority database. All ledgers share the same serialization lock."""

from contextlib import contextmanager
import os
import re

from alpha_research.domain.authority_control import ARMED, GLOBAL_SCOPE
from alpha_research.errors import ResearchControlError
from .authority_records import CanaryRecords, DeploymentRecords, GrantRecords, RecoveryRecords, SpendRecords
from .pool import DatabaseError, ServicePool, transaction
from .sql import authority_schema as schema


def _ensure_installed(queries, ledger):
    """Preinstalled objects need no CREATE or schema ownership privileges."""
    names = list(ledger.tables) + [name for name, _ in ledger.indexes]
    expected = ({(name, "r", None) for name in ledger.tables}
                | {(name, "i", table) for name, table in ledger.indexes})
    if set(queries.all(schema.INSTALLED, (names,))) != expected:
        queries.run(ledger.ddl)
        if set(queries.all(schema.INSTALLED, (names,))) != expected:
            raise ResearchControlError("authority tables or indexes unavailable")


def _endpoint(queries):
    queries.run(schema.PIN_PATH)
    research, authority = queries.one(schema.SCHEMAS)
    if research is not None:
        raise ResearchControlError("dedicated authority database required")
    observed = queries.one(schema.TARGET)
    if not observed:
        raise ResearchControlError("authority target unavailable")
    return observed[0], authority


def inspect_authority_target(connection):
    """Deployment-only discovery. Never provision the ledger or approve its endpoint here."""
    with transaction(connection, readonly=True) as queries:
        target, namespace = _endpoint(queries)
        return {"authority_target": target, "schema_present": namespace is not None}


def _prepare(queries, *, target, write, initialize):
    observed, authority = _endpoint(queries)
    if observed != target:
        raise ResearchControlError("authority target mismatch")
    if write:
        queries.run(schema.TIMEOUT)
        queries.run(schema.SERIALIZE)
    if initialize:
        # Another initializer may have committed while we waited for the lock.
        # A missing row (or table) in an existing namespace is never a fresh latch.
        _, authority = queries.one(schema.SCHEMAS)
        if authority is None:
            queries.run(schema.CREATE_SCHEMA)
            queries.run(schema.SEARCH_PATH)
            queries.run(schema.CANARY.ddl)
            queries.run(schema.FIRST_CONTROL, (GLOBAL_SCOPE, ARMED))
    queries.run(schema.SEARCH_PATH)
    if queries.one(schema.CURRENT_SCHEMA)[0] != "research_authority":
        raise ResearchControlError("authority schema missing")


class AuthorityDatabase:
    def __init__(self, dsn, *, environment=None):
        if not isinstance(dsn, str) or not dsn.strip():
            raise ResearchControlError("authority PostgreSQL connection required")
        self._target = (os.environ if environment is None else environment).get("ALPHA_RESEARCH_DB_AUTHORITY_TARGET")
        if not isinstance(self._target, str) or not re.fullmatch("[0-9a-f]{64}", self._target):
            raise ResearchControlError("authority target required")
        try:
            self._pool = ServicePool(dsn, mappings=False)
        except DatabaseError:
            raise ResearchControlError("authority transaction rejected or unavailable") from None

    @contextmanager
    def _transaction(self, records, ledger, *, write, initialize):
        try:
            with self._pool.transaction(readonly=not (write or initialize)) as queries:
                _prepare(queries, target=self._target, write=write or initialize, initialize=initialize)
                if initialize and ledger is not None and ledger is not schema.CANARY:
                    _ensure_installed(queries, ledger)
                yield records(queries)
        except ResearchControlError:
            raise
        except (DatabaseError, ValueError, TypeError):
            raise ResearchControlError("authority transaction rejected or unavailable") from None

    def grants(self, *, write=False, initialize=False):
        return self._transaction(GrantRecords, schema.GRANTS, write=write, initialize=initialize)

    def spend(self, *, write=False, initialize=False):
        return self._transaction(SpendRecords, schema.SPEND, write=write, initialize=initialize)

    def recovery(self, *, write=False, initialize=False):
        return self._transaction(RecoveryRecords, schema.MODEL_RECOVERY, write=write, initialize=initialize)

    def canary(self, *, write=False, initialize=False):
        return self._transaction(CanaryRecords, schema.CANARY, write=write, initialize=initialize)

    def deployment(self, *, write=False, initialize=False):
        return self._transaction(DeploymentRecords, None, write=write, initialize=initialize)

    def close(self):
        self._pool.close()
