"""Account history is written only by the bound simulation runtime."""

from alpha_research.domain.operations.common import require
from alpha_research.domain.operations.history import index_history

from .roles import LOGINS
from .task_session import task_transaction


def save_history(database, binding, scan):
    with task_transaction(database) as session:
        require(session.login == LOGINS["RUNTIME"] and session.source_type == "LIVE", "42501")
        return index_history(session.records, binding.origin, binding.account_namespace, scan)
