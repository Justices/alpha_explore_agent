"""The only PostgreSQL driver boundary. Pools belong to an explicit service lifetime."""

from contextlib import contextmanager
import os
from threading import Thread, current_thread, main_thread
from weakref import finalize

from .sql import Statement
from .sql import session as sql


class DatabaseError(RuntimeError):
    """No connection string, database message, or parameters cross this boundary."""

    def __init__(self, code, sqlstate=None):
        super().__init__(code)
        self.code = code
        self.sqlstate = sqlstate


def _driver_error(exc):
    """A business revision conflict carries a trusted server-side constraint identifier."""
    state = getattr(exc, "sqlstate", None)
    if state in ("40001", "40P01"):
        marker = getattr(getattr(exc, "diag", None), "constraint_name", None)
        changed = state == "40001" and marker == "ar_revision_mismatch"
        return DatabaseError("REVISION_CONFLICT" if changed else "TRANSACTION_ABORTED", state)
    return DatabaseError("DATABASE_UNAVAILABLE", state)


def _reset(connection):
    # DISCARD also removes prepared statements. Disable the matching driver cache.
    try:
        connection.execute(sql.RESET.text)
    except Exception:
        # Pool maintenance runs outside the transaction's exception handler.
        connection.close()


def _finalize_pool(pid, pool):
    if os.getpid() != pid:
        return
    # The last reference can disappear inside the driver's reset callback.
    # Pool.close joins the maintenance workers, including that very thread.
    if current_thread() is main_thread():
        pool.close()
    else:
        Thread(target=pool.close, name="postgres-pool-cleanup", daemon=True).start()


def _driver_pool(dsn, max_size, mappings):
    try:
        from psycopg import Connection, Error, OperationalError
        from psycopg.conninfo import conninfo_to_dict
        from psycopg.rows import dict_row, tuple_row
        from psycopg_pool import ConnectionPool, PoolClosed, PoolTimeout, TooManyRequests
    except ImportError:
        raise DatabaseError("POSTGRESQL_DRIVER_REQUIRED") from None

    class ServiceConnection(Connection):
        # Workers can log connection failures and broken connections directly.
        @classmethod
        def connect(cls, *args, **kwargs):
            try:
                return super().connect(*args, **kwargs)
            except (Error, ValueError, TypeError, OSError):
                raise OperationalError("database connection unavailable") from None

        def __repr__(self):
            return "<PostgreSQL service connection>"

    def check_connection(connection):
        try:
            ConnectionPool.check_connection(connection)
        except (Error, OSError):
            raise OperationalError("database connection unavailable") from None

    try:
        options = conninfo_to_dict(dsn)
        pool = ConnectionPool(
            connection_class=ServiceConnection,
            kwargs={**options, "row_factory": dict_row if mappings else tuple_row,
                    "connect_timeout": 5, "autocommit": True, "prepare_threshold": None},
            min_size=0, max_size=max_size, max_waiting=max_size * 2, num_workers=1,
            timeout=6, reconnect_timeout=5, open=False, reset=_reset,
            check=check_connection,
        )
        pool.open()
    except (Error, ValueError, TypeError):
        raise DatabaseError("INVALID_DATABASE_CONFIGURATION") from None
    return pool, (Error, PoolClosed, PoolTimeout, TooManyRequests)


class ServicePool:
    def __init__(self, dsn, *, max_size=4, mappings=True):
        if not isinstance(dsn, str) or not dsn.strip():
            raise DatabaseError("DATABASE_NOT_CONFIGURED")
        if type(max_size) is not int or max_size < 1:
            raise DatabaseError("INVALID_DATABASE_CONFIGURATION")
        self._pid = os.getpid()
        self._pool, self._errors = _driver_pool(dsn, max_size, mappings)
        # Also clean up standalone ledger instances constructed by library clients.
        self._cleanup = finalize(self, _finalize_pool, self._pid, self._pool)

    def close(self):
        # Explicit owners always wait for their own pool, exactly once.
        if self._cleanup.detach() and os.getpid() == self._pid:
            self._pool.close()

    @contextmanager
    def connection(self):
        if self._pid != os.getpid():
            raise DatabaseError("DATABASE_PROCESS_CHANGED")
        try:
            with self._pool.connection() as connection:
                yield connection
        except self._errors as exc:
            # This includes deferred failures at commit. Never replay a transaction.
            raise _driver_error(exc) from None

    @contextmanager
    def transaction(self, *, readonly):
        with self.connection() as connection, transaction(connection, readonly=readonly) as queries:
            yield queries

    @contextmanager
    def pinned(self, connection, *, readonly):
        """Translate failures in the calling thread without checking out a second backend."""
        if self._pid != os.getpid():
            raise DatabaseError("DATABASE_PROCESS_CHANGED")
        try:
            with transaction(connection, readonly=readonly) as queries:
                yield queries
        except self._errors as exc:
            raise _driver_error(exc) from None


class Queries:
    """Consume rows inside the lease. Callers never own a cursor or commit."""

    def __init__(self, connection):
        self._connection = connection

    def _execute(self, statement, values):
        if self._connection is None:
            raise DatabaseError("DATABASE_SESSION_EXPIRED")
        if not isinstance(statement, Statement):
            raise TypeError("A named PostgreSQL statement is required")
        return self._connection.execute(statement.text, values or None)

    def one(self, statement, values=()):
        with self._execute(statement, values) as cursor:
            return cursor.fetchone()

    def all(self, statement, values=()):
        with self._execute(statement, values) as cursor:
            return cursor.fetchall()

    def batches(self, statement, values=(), *, size):
        """Read a bounded deployment snapshot. This cursor cannot outlive the transaction."""
        if self._connection is None:
            raise DatabaseError("DATABASE_SESSION_EXPIRED")
        if not isinstance(statement, Statement) or type(size) is not int or size <= 0:
            raise ValueError("Invalid scan")
        with self._connection.cursor(name="ar_snapshot") as cursor:
            cursor.execute(statement.text, values or None)
            while rows := cursor.fetchmany(size):
                yield rows

    def run(self, statement, values=()):
        with self._execute(statement, values) as cursor:
            return cursor.rowcount

    def expire(self):
        self._connection = None


@contextmanager
def transaction(connection, *, readonly):
    from psycopg import InterfaceError, OperationalError

    committing = False
    try:
        with connection.transaction():
            queries = Queries(connection)
            try:
                queries.run(sql.READ if readonly else sql.WRITE)
                yield queries
            finally:
                queries.expire()
            committing = not readonly
    except (InterfaceError, OperationalError, OSError) as exc:
        state = getattr(exc, "sqlstate", None)
        # A disconnect during COMMIT can follow a durable write. A server
        # rejection (including a deferred constraint) is a different result.
        if committing and (not state or state.startswith("08") or state in {"57P01", "57P02", "57P03", "40003"}):
            raise DatabaseError("COMMIT_UNKNOWN", state) from None
        raise


@contextmanager
def deployment_connection(dsn):
    """Owner-only setup uses an unpooled connection for scripts with explicit commits."""
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as connection:
        yield connection


@contextmanager
def role_probe(dsn, *, readonly):
    """Check one credential against its actual server without starting a temporary pool."""
    try:
        from psycopg import Error, connect
        from psycopg.rows import dict_row
    except ImportError:
        raise DatabaseError("POSTGRESQL_DRIVER_REQUIRED") from None
    if not isinstance(dsn, str) or not dsn.strip():
        raise DatabaseError("DATABASE_NOT_CONFIGURED")
    try:
        with connect(dsn, autocommit=True, connect_timeout=5, row_factory=dict_row) as connection:
            with transaction(connection, readonly=readonly) as queries:
                yield queries
    except (Error, OSError, TypeError, ValueError) as exc:
        raise _driver_error(exc) from None


def utility_environment(connection):
    """Pin PostgreSQL utilities to the very server inspected by the owner.

    Do not pass connection strings in argv, inherit unrelated environment secrets or
    substitute a default database when a connection uses multiple hosts.
    """
    info = connection.info
    env = {key: value for key, value in os.environ.items()
           if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE",
                              "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL", "LD_LIBRARY_PATH"}}
    for name in ("passfile", "sslmode", "sslcert", "sslkey", "sslrootcert", "sslcrl", "channel_binding",
                 "gssencmode", "krbsrvname", "requirepeer"):
        value = info.get_parameters().get(name)
        if value:
            env["PG" + name.upper().replace("_", "")] = str(value)
    env.update(PGHOST=info.host, PGPORT=str(info.port), PGUSER=info.user,
               PGDATABASE=info.dbname, PGCONNECT_TIMEOUT="5")
    if info.hostaddr:
        env["PGHOSTADDR"] = info.hostaddr
    if info.password:
        env["PGPASSWORD"] = info.password
    return env
