"""PostgreSQL entry points. No deployment credentials in task configuration."""

from contextlib import closing, contextmanager
from functools import partial

from alpha_research.application.catalog_operations import CatalogMaintenance
from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount
from alpha_research.application.database import ResearchDatabases, database_scope, uses_brain_login
from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.state.postgresql.catalog import catalog_reader, catalog_writer
from alpha_research.state.postgresql.catalog_evidence import catalog_inputs


@contextmanager
def open_catalog_queries(*, environment=None, databases=None):
    with database_scope(environment, databases) as db, catalog_reader(db.role("READ")) as reader:
        yield reader


@contextmanager
def open_catalog_maintenance(*, environment=None, databases=None):
    with database_scope(environment, databases) as db:
        database = db.role("CATALOG")
        yield CatalogMaintenance(db.binding, read=partial(catalog_reader, database),
                                 write=partial(catalog_writer, database))


@contextmanager
def open_catalog_inputs(*, environment=None, readonly=False):
    with database_scope(environment) as db, catalog_inputs(db.role("EVIDENCE"), readonly=readonly) as inputs:
        yield inputs


@contextmanager
def open_catalog_source():
    with closing(DatabaseAccount()) as account:
        yield account.catalog_maintenance


def refresh_platform_catalog(key):
    if uses_brain_login():
        with (closing(DatabaseAccount()) as account,
              closing(ResearchDatabases.for_brain(account)) as databases,
              open_catalog_maintenance(databases=databases) as maintenance):
            return maintenance.refresh(key, account.catalog_maintenance)
    with open_catalog_maintenance() as maintenance:
        if maintenance.binding.source_type != "LIVE":
            raise CatalogStorageError("CATALOG_BINDING_MISMATCH")
        with open_catalog_source() as source:
            return maintenance.refresh(key, source)
