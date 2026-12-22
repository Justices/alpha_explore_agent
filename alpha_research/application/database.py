"""Resolve the deployment binding once at the composition boundary."""

import os

from alpha_research.domain.catalog_storage import CatalogBinding, CatalogStorageError
from alpha_research.state.postgresql.transactions import Transactions


def open_database(role, environment):
    config = os.environ if environment is None else environment
    try:
        binding = CatalogBinding(
            config["ALPHA_RESEARCH_DB_PROJECT"], config["ALPHA_RESEARCH_DB_ORIGIN"],
            config["ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE"], config["ALPHA_RESEARCH_DB_SOURCE"],
        )
        dsn = config[f"ALPHA_RESEARCH_DB_{role}_DSN"]
    except KeyError:
        raise CatalogStorageError("DATABASE_NOT_CONFIGURED") from None
    return binding, Transactions(dsn, binding)
