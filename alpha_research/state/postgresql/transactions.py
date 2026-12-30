"""Research transactions bind the project and account on every checkout."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Lock
from uuid import UUID

from alpha_research.domain.catalog_storage import CatalogStorageError
from .pool import DatabaseError, Queries, ServicePool, role_probe, transaction
from .roles import LOGINS
from .sql import session as sql
from .sql.inventory import REGISTRY_TRUSTED

SCHEMA_VERSION = 3


@dataclass(frozen=True)
class RoleTarget:
    deployment: UUID
    login: str

    @classmethod
    def configured(cls, expected, role):
        if role not in LOGINS:
            raise CatalogStorageError("DATABASE_NOT_CONFIGURED")
        try:
            return cls(UUID(str(expected)), LOGINS[role])
        except ValueError:
            raise CatalogStorageError("DATABASE_TARGET_REQUIRED") from None

    def verify(self, queries):
        queries.run(sql.RESEARCH_PATH)
        if (not queries.one(REGISTRY_TRUSTED)["ok"] or
                not queries.one(sql.TARGET, (self.deployment, self.login, SCHEMA_VERSION))["ok"]):
            raise CatalogStorageError("DATABASE_ACCESS_DENIED", "42501")


@dataclass(frozen=True)
class BoundSession:
    queries: Queries = field(repr=False)
    project_id: UUID
    account_id: UUID
    source_type: str

    def catalog_row(self, version, statement, parameters):
        if (version.project_id != self.project_id or version.account_id != self.account_id
                or version.source_type != self.source_type):
            raise CatalogStorageError("CATALOG_BINDING_MISMATCH")
        return self.queries.one(statement, parameters)


def _bind(queries, binding, target):
    queries.run(sql.UTC)
    target.verify(queries)
    identity = queries.one(sql.BINDING, (
        binding.project_key, binding.origin, binding.account_namespace, binding.source_type,
    ))
    if identity is None:
        raise CatalogStorageError("CATALOG_BINDING_NOT_FOUND")
    return BoundSession(queries, **identity)


def _failure(exc):
    state = exc.sqlstate
    if state == "55P03":
        return CatalogStorageError("CATALOG_BUSY", state)
    if exc.code == "REVISION_CONFLICT":
        return CatalogStorageError("CATALOG_CHANGED", state)
    if state in ("40001", "40P01"):
        return CatalogStorageError("TRANSACTION_ABORTED", state)
    if state == "42501":
        return CatalogStorageError("DATABASE_ACCESS_DENIED", state)
    if state and state.startswith(("22", "23", "P0")):
        return CatalogStorageError("CATALOG_REJECTED", state)
    return CatalogStorageError(exc.code, state)


def verify_roles(dsns, deployment):
    """Probe all configured services before admission, including the lazy ones."""
    for role, dsn in dsns.items():
        if not dsn:
            continue
        target = RoleTarget.configured(deployment, role)
        try:
            with role_probe(dsn, readonly=True) as queries:
                target.verify(queries)
        except DatabaseError as exc:
            if exc.code == "DATABASE_UNAVAILABLE" and (not exc.sqlstate or exc.sqlstate.startswith("08")):
                raise _failure(exc) from None
            raise CatalogStorageError("DATABASE_TARGET_MISMATCH_" + role) from None
        except CatalogStorageError:
            raise CatalogStorageError("DATABASE_TARGET_MISMATCH_" + role) from None


def open_brain_workspace(dsn, base, namespace, *, target):
    """Use the supervisor's restricted admission function before borrowing bound roles."""
    try:
        with role_probe(dsn, readonly=False) as queries:
            target.verify(queries)
            return queries.one(sql.OPEN_BRAIN_WORKSPACE, (base, namespace))["project_key"]
    except DatabaseError as exc:
        raise _failure(exc) from None


class _HeldSession:
    """A revoked handle cannot borrow another session or cross an ownership epoch."""

    def __init__(self, pool, connection, binding, target, key):
        self._pool = pool
        self._connection = connection
        self._binding = binding
        self._target = target
        self._key = key
        self._serial = Lock()

    @property
    def revoked(self):
        connection = self._connection
        return connection is None or connection.closed

    @contextmanager
    def transaction(self, *, readonly):
        with self._serial:
            if self._connection is None:
                raise CatalogStorageError("ACCOUNT_RUNTIME_LOST")
            try:
                with self._pool.pinned(self._connection, readonly=readonly) as queries:
                    session = _bind(queries, self._binding, self._target)
                    key = queries.one(sql.LOCK_KEY, (session.account_id,))["key"]
                    if self._key != key or not queries.one(sql.HOLDS_LOCK, (key, key))["ok"]:
                        self._connection = None
                        raise CatalogStorageError("ACCOUNT_RUNTIME_LOST")
                    yield session
            except CatalogStorageError:
                self._connection = None
                raise
            except DatabaseError as exc:
                if exc.code == "COMMIT_UNKNOWN":
                    self._connection = None
                    raise _failure(exc) from None
                if not exc.sqlstate or exc.sqlstate.startswith(("08", "57")):
                    self._connection = None
                    raise CatalogStorageError("ACCOUNT_RUNTIME_LOST") from None
                raise _failure(exc) from None

    def revoke(self):
        with self._serial:
            self._connection = None


class Transactions:
    def __init__(self, dsn, binding, *, target=None, max_size=4, keep_ready=False):
        self._binding = binding
        self._target = target
        self._control = None
        try:
            self._pool = ServicePool(dsn, max_size=max_size, keep_ready=keep_ready)
        except DatabaseError as exc:
            raise _failure(exc) from None

    @contextmanager
    def transaction(self, *, readonly):
        try:
            with self._pool.transaction(readonly=readonly) as queries:
                yield _bind(queries, self._binding, self.target)
        except DatabaseError as exc:
            raise _failure(exc) from None

    @property
    def target(self):
        if self._target is None:
            raise CatalogStorageError("DATABASE_TARGET_REQUIRED")
        return self._target

    @property
    def control(self):
        held = self._control
        if held is None:
            raise CatalogStorageError("ACCOUNT_RUNTIME_LOST")
        return held

    @contextmanager
    def owner(self, *, scope=None):
        """Pin a session lock without leaving a transaction open during work."""
        try:
            with self._pool.connection() as connection:
                key = None
                held = None
                try:
                    with transaction(connection, readonly=False) as queries:
                        session = _bind(queries, self._binding, self.target)
                        lock_id = (session.account_id if scope is None else
                                   f"{session.project_id}:{session.account_id}:{scope!r}")
                        value = queries.one(sql.LOCK_KEY, (lock_id,))["key"]
                        if not queries.one(sql.TRY_LOCK, (value,))["ok"]:
                            raise CatalogStorageError("ACCOUNT_RUNTIME_BUSY")
                        key = value
                    if scope is None:
                        held = _HeldSession(self._pool, connection, self._binding, self.target, key)
                        self._control = held
                    yield held
                finally:
                    if held is not None:
                        held.revoke()
                        if self._control is held:
                            self._control = None
                    if key is not None:
                        try:
                            with transaction(connection, readonly=False) as queries:
                                if not queries.one(sql.UNLOCK, (key,))["ok"]:
                                    raise CatalogStorageError("DATABASE_UNAVAILABLE")
                        except BaseException:
                            connection.close()
                            raise
        except DatabaseError as exc:
            raise _failure(exc) from None

    def close(self):
        if self._control is not None:
            self._control.revoke()
        self._pool.close()
