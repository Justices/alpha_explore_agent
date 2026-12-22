"""PostgreSQL entry points. No deployment credentials in task configuration."""

from contextlib import closing, contextmanager

from alpha_research.application.catalog_operations import CatalogMaintenance
from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount
from alpha_research.application.database import open_database
from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.state.postgresql.catalog import CatalogPublisher, CatalogQueries
from alpha_research.state.postgresql.catalog_evidence import CatalogEvidence, CatalogInputReader


@contextmanager
def open_catalog_queries(*, environment=None):
    _, database = open_database("READ", environment)
    with closing(database), database.transaction(readonly=True) as session:
        yield CatalogQueries(session)


@contextmanager
def open_catalog_maintenance(*, environment=None):
    binding, database = open_database("CATALOG", environment)

    @contextmanager
    def read():
        with database.transaction(readonly=True) as session:
            yield CatalogQueries(session)

    @contextmanager
    def write():
        with database.transaction(readonly=False) as session:
            yield CatalogPublisher(session)

    with closing(database):
        yield CatalogMaintenance(binding, read=read, write=write)


@contextmanager
def open_catalog_inputs(*, environment=None, readonly=False):
    _, database = open_database("EVIDENCE", environment)
    with closing(database), database.transaction(readonly=readonly) as session:
        yield CatalogInputReader(session) if readonly else CatalogEvidence(session)


@contextmanager
def open_catalog_source():
    with closing(DatabaseAccount()) as account:
        yield account.catalog_maintenance


def refresh_platform_catalog(key):
    with open_catalog_maintenance() as maintenance:
        if maintenance.binding.source_type != "LIVE":
            raise CatalogStorageError("CATALOG_BINDING_MISMATCH")
        with open_catalog_source() as source:
            return maintenance.refresh(key, source)
