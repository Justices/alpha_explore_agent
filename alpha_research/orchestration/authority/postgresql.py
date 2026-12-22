"""Connection and transaction boundary for the isolated authorization service only."""

from contextlib import contextmanager
import os

from alpha_research.errors import ResearchControlError


def authority_dsn(environment=None):
    value = (os.environ if environment is None else environment).get("ALPHA_RESEARCH_DB_AUTHORITY_DSN")
    if not value or not value.strip():
        raise ResearchControlError("authority PostgreSQL connection not configured")
    return value


@contextmanager
def authority_transaction(dsn, *, write=False, initialize=False):
    """Serialize grant consumption, revocation, stop and spending in the same database."""
    import psycopg

    if not isinstance(dsn, str) or not dsn.strip():
        raise ResearchControlError("authority PostgreSQL connection required")
    try:
        with psycopg.connect(dsn, connect_timeout=5) as db:
            if write or initialize:
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                db.execute("SET LOCAL lock_timeout = '10s'")
                db.execute("SELECT pg_catalog.pg_advisory_xact_lock(9142601, 1)")
            else:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            if db.execute("SELECT pg_catalog.to_regnamespace('ar') IS NOT NULL").fetchone()[0]:
                raise ResearchControlError("dedicated authority database required")
            if initialize:
                db.execute("CREATE SCHEMA IF NOT EXISTS research_authority")
            db.execute("SET LOCAL search_path = research_authority, pg_temp")
            if db.execute("SELECT current_schema()").fetchone()[0] != "research_authority":
                raise ResearchControlError("authority schema missing")
            yield db
    except ResearchControlError:
        raise
    except (psycopg.Error, ValueError, TypeError):
        raise ResearchControlError("authority transaction rejected or unavailable") from None
