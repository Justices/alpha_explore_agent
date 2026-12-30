"""Shared task transaction errors, worker identity and account-bound results."""

from contextlib import contextmanager
from dataclasses import asdict

from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.research_contract import require_current_research_contract
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import canonical_json_text


@contextmanager
def task_transaction(database, *, readonly=False, missing="EVIDENCE_UNAVAILABLE"):
    try:
        with database.transaction(readonly=readonly) as session:
            yield session
    except CatalogStorageError as error:
        codes = {"CATALOG_CHANGED": "TASK_CHANGED", "CATALOG_REJECTED": "TASK_REJECTED",
                 "CATALOG_BINDING_NOT_FOUND": "TASK_BINDING_NOT_FOUND"}
        # Only dedicated operation outcomes grant wait or conflict semantics. A generic
        # constraint violation (including one deferred until commit) is never a retry.
        outcomes = {"P0409": "OPERATION_CONFLICT", "P0428": "PRECONDITION_REQUIRED",
                    "P0410": "CAPACITY_WAIT", "P0411": "RUNTIME_UNCONFIRMED",
                    "40P01": "TRANSACTION_ABORTED", "P0002": missing}
        code = outcomes.get(error.sqlstate, codes.get(error.code, error.code))
        raise TaskStorageError(code, error.sqlstate) from None


def worker_identity(grant, *, runtime_id=None):
    require_current_research_contract({"research_contract_version": grant.contract_version})
    fields = {**asdict(grant), "lease": str(grant.lease)}
    if runtime_id is not None:
        fields["runtime_id"] = runtime_id
    return canonical_json_text(fields)


def result(session, statement, *values):
    row = session.queries.one(statement, (session.account_id, session.project_id, *values))
    if row is None or row["result"] is None:
        from .sql import reviews, tasks
        if statement in (reviews.TASK_GOAL, tasks.TASK_SNAPSHOT, tasks.OBSERVE_LAUNCH, tasks.TASK_MODEL_TOTALS):
            raise TaskStorageError("TASK_NOT_FOUND")
        if statement in (tasks.DISPOSITION_RECEIPT, tasks.OPERATION_RECEIPT,
                         tasks.ACTION_RECEIPT, tasks.QUEUE_RECEIPT):
            raise TaskStorageError("OPERATION_NOT_FOUND")
        raise TaskStorageError("EVIDENCE_UNAVAILABLE")
    return row["result"]
