"""Separate database privileges for exporting, manual editing and task cleanup."""

from hashlib import sha256
from uuid import UUID, uuid4

from alpha_research.domain.task_execution import TaskStorageError, current_revision
from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text
from .sql import workbench as sql
from .task_session import result, task_transaction


def _verified(row):
    if not row or sha256(row["body"]).hexdigest() != row["digest"]:
        raise TaskStorageError("INVALID_EVIDENCE")
    return row["body"], '"' + row["digest"] + '"'


def read_manual(database):
    with task_transaction(database, readonly=True) as session:
        return _verified(session.queries.one(
            sql.READ_MANUAL_RECORDS,
            (session.project_id,)))


def save_manual(database, records, expected):
    with task_transaction(database) as session:
        row = session.queries.one(
            sql.REPLACE_MANUAL_RECORDS,
            (session.project_id, expected[1:-1], canonical_json_bytes(records)))
        return '"' + row["digest"] + '"'


def export_evidence(database, evidence_id):
    with task_transaction(database, readonly=True) as session:
        row = session.queries.one(
            sql.EXPORT_RECORD,
            (session.account_id, session.project_id, UUID(evidence_id)))
        if not row:
            raise TaskStorageError("EVIDENCE_NOT_FOUND")
        return _verified(row)


def delete_task(database, snapshot):
    with task_transaction(database) as session:
        return result(session, sql.REMOVE_TASK,
                      canonical_json_text({**current_revision(snapshot), "confirm": snapshot.get("confirm")}))


def cleanup(database, task_id, previous=None, operation=None):
    with task_transaction(database) as session:
        return result(session, sql.CLEANUP_TASK,
                      task_id, previous, operation or uuid4().hex)
