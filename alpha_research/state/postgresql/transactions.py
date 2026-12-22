"""Bounded process-local connections. The use case owns the transaction boundary."""

from contextlib import contextmanager
from dataclasses import dataclass
import os
from uuid import UUID

from alpha_research.domain.catalog_storage import CatalogStorageError


@dataclass(frozen=True)
class BoundSession:
    connection: object
    project_id: UUID
    account_id: UUID
    source_type: str

    def catalog_row(self, version, statement, parameters):
        """Bind every catalog operation carrying an external version to this transaction's owner."""
        if (version.project_id != self.project_id or version.account_id != self.account_id
                or version.source_type != self.source_type):
            raise CatalogStorageError("CATALOG_BINDING_MISMATCH")
        return self.connection.execute(statement, parameters).fetchone()


def _bind(connection, binding):
    identity = connection.execute(
        """SELECT p.project_id, a.account_id, a.source_type
           FROM ar.project p CROSS JOIN ar.platform_account a
           WHERE p.project_key=%s AND a.origin=%s
             AND a.account_namespace=%s AND a.source_type=%s""",
        (binding.project_key, binding.origin, binding.account_namespace, binding.source_type),
    ).fetchone()
    if identity is None:
        raise CatalogStorageError("CATALOG_BINDING_NOT_FOUND")
    return BoundSession(connection, **identity)


def _failure(exc):
    state = getattr(exc, "sqlstate", None)
    if state == "40001":
        return CatalogStorageError("CATALOG_CHANGED", state)
    if state == "42501":
        return CatalogStorageError("DATABASE_ACCESS_DENIED", state)
    if state and state.startswith(("22", "23", "P0")):
        return CatalogStorageError("CATALOG_REJECTED", state)
    return CatalogStorageError("DATABASE_UNAVAILABLE", state)


class Transactions:
    """One pool per deployment identity, never shared across fork boundaries."""

    def __init__(self, dsn, binding, *, max_size=4):
        if not isinstance(dsn, str) or not dsn.strip():
            raise CatalogStorageError("DATABASE_NOT_CONFIGURED")
        try:
            from psycopg import Connection, Error, OperationalError
            from psycopg.conninfo import conninfo_to_dict
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool, PoolClosed, PoolTimeout, TooManyRequests
        except ImportError:
            raise CatalogStorageError("POSTGRESQL_DRIVER_REQUIRED") from None

        class ServiceConnection(Connection):
            # Pool workers log connector exceptions and broken connection reprs
            # outside our transaction handler. Keep deployment identities private.
            @classmethod
            def connect(cls, *args, **kwargs):
                try:
                    return super().connect(*args, **kwargs)
                except (Error, ValueError, TypeError, OSError):
                    raise OperationalError("database connection unavailable") from None

            def __repr__(self):
                return "<PostgreSQL service connection>"

        self._errors = (Error, PoolClosed, PoolTimeout, TooManyRequests)
        self._pid = os.getpid()
        self._binding = binding
        try:
            # Parse before starting pool workers. Never log malformed connection strings.
            options = conninfo_to_dict(dsn)
            self._pool = ConnectionPool(
                connection_class=ServiceConnection,
                kwargs={**options, "row_factory": dict_row, "connect_timeout": 5},
                min_size=0, max_size=max_size, max_waiting=max_size * 2,
                timeout=6, reconnect_timeout=5, open=False,
            )
            self._pool.open()
        except (Error, ValueError, TypeError):
            raise CatalogStorageError("INVALID_DATABASE_CONFIGURATION") from None

    @contextmanager
    def transaction(self, *, readonly):
        if self._pid != os.getpid():
            raise CatalogStorageError("DATABASE_PROCESS_CHANGED")
        try:
            with self._pool.connection() as connection:
                with connection.transaction():
                    if readonly:
                        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    else:
                        connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE")
                    connection.execute("SET LOCAL search_path = pg_catalog, ar, pg_temp")
                    connection.execute("SET LOCAL TIME ZONE 'UTC'")
                    yield _bind(connection, self._binding)
        except self._errors as exc:
            # Includes errors from deferred constraints at COMMIT. No implicit reissue.
            raise _failure(exc) from None

    @contextmanager
    def owner(self, *, scope=None):
        """Hold only a session lock between transactions. Never pool a connection with a lock."""
        if self._pid != os.getpid():
            raise CatalogStorageError("DATABASE_PROCESS_CHANGED")
        try:
            with self._pool.connection() as connection:
                key = None
                try:
                    with connection.transaction():
                        session = _bind(connection, self._binding)
                        lock_id = (session.account_id if scope is None else
                                   f"{session.project_id}:{session.account_id}:{scope!r}")
                        value = connection.execute(
                            "SELECT hashtextextended(%s::text,0) AS key", (lock_id,)
                        ).fetchone()["key"]
                        if not connection.execute(
                            "SELECT pg_try_advisory_lock(%s::bigint) AS ok", (value,)
                        ).fetchone()["ok"]:
                            raise CatalogStorageError("ACCOUNT_RUNTIME_BUSY")
                        key = value
                    yield
                finally:
                    if key is not None:
                        try:
                            connection.execute("SELECT pg_advisory_unlock(%s::bigint)", (key,))
                        except self._errors:
                            connection.close()
                            raise
        except self._errors as exc:
            raise _failure(exc) from None

    def close(self):
        if os.getpid() == self._pid:
            self._pool.close()
