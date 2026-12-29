"""Wire the independent authority service to its own database only."""

from contextlib import closing, contextmanager
import os

from alpha_research.errors import ResearchControlError
from alpha_research.state.postgresql.authority import AuthorityDatabase


def authority_dsn(environment=None):
    value = (os.environ if environment is None else environment).get("ALPHA_RESEARCH_DB_AUTHORITY_DSN")
    if not value or not value.strip():
        raise ResearchControlError("authority PostgreSQL connection not configured")
    return value


def authority_store(source):
    """A standalone ledger accepts a DSN. A hosted ledger borrows the service's database."""
    return source if isinstance(source, AuthorityDatabase) else AuthorityDatabase(source)


@contextmanager
def authority_transaction(dsn, *, write=False, initialize=False, environment=None):
    """A one-shot deployment inspection owns a short-lived authority pool."""
    with (closing(AuthorityDatabase(dsn, environment=environment)) as database,
          database.deployment(write=write, initialize=initialize) as records):
        yield records
