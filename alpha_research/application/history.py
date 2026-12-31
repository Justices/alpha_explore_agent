"""Explicit CLI maintenance. Never start a research supervisor or claim a slot."""

from contextlib import closing
from datetime import datetime, timezone

from alpha_research.application.database import ResearchDatabases, uses_brain_login
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount
from alpha_research.integrations.brain.runtime.history import HistoryUnavailable, collect_history
from alpha_research.state.postgresql.history import save_history


def synchronize_account_history(account, databases):
    binding = databases.binding
    if (binding.source_type != "LIVE" or binding.origin != account.origin
            or binding.account_namespace != account.account_namespace()):
        raise TaskStorageError("TASK_BINDING_NOT_FOUND")
    runtime = databases.role("RUNTIME")
    try:
        with account.transport.verified(binding.account_namespace, account.is_closing, login=False) as channel:
            scan = collect_history(channel, datetime.now(timezone.utc))
    except HistoryUnavailable as error:
        raise TaskStorageError(error.code) from None
    return save_history(runtime, binding, scan)


def sync_backtest_cache():
    if not uses_brain_login():
        raise TaskStorageError("DATABASE_NOT_CONFIGURED")
    with closing(DatabaseAccount()) as account, closing(ResearchDatabases.for_brain(account)) as databases:
        return synchronize_account_history(account, databases)
