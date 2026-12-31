"""Separate database privileges for exporting, manual editing and task cleanup."""

from hashlib import sha256
from uuid import UUID, uuid4

from alpha_research.domain.task_execution import TaskStorageError, current_revision
from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.domain.manual_records import validate_workbench_records
from alpha_research.domain.operations.common import require, reject
from alpha_research.domain.operations import workbench_actions
from .sql.records import LOCK_PROJECT
from .task_session import result, task_transaction


def _verified(row):
    if not row or sha256(row["body"]).hexdigest() != row["digest"]:
        raise TaskStorageError("INVALID_EVIDENCE")
    return row["body"], '"' + row["digest"] + '"'


def read_manual(database):
    with task_transaction(database, readonly=True) as session:
        project = session.records.require("project", columns=("manual_bytes", "manual_etag"))
        return _verified(dict(body=project["manual_bytes"], digest=project["manual_etag"]))


def save_manual(database, records, expected):
    with task_transaction(database) as session:
        session.queries.run(LOCK_PROJECT, (session.project_id,))
        project = session.records.require("project")
        require(expected == '"' + project["manual_etag"] + '"', "40001")
        try:
            validate_workbench_records(records)
        except ValueError:
            reject()
        saved = session.records.update("project", project, manual_bytes=canonical_json_bytes(records),
                                       manual_revision=project["manual_revision"] + 1)
        return '"' + saved["manual_etag"] + '"'


def export_evidence(database, evidence_id):
    with task_transaction(database, readonly=True) as session:
        require(session.login == "task_export", "42501")
        row = workbench_actions.export_record(session.records, str(UUID(evidence_id)))
        if not row:
            raise TaskStorageError("EVIDENCE_NOT_FOUND")
        return _verified(dict(body=row["body"], digest=row["bytes_sha"]))


def delete_task(database, snapshot):
    with task_transaction(database) as session:
        return result(session, workbench_actions.remove_task,
                      {**current_revision(snapshot), "confirm": snapshot.get("confirm")})


def cleanup(database, task_id, previous=None, operation=None):
    with task_transaction(database) as session:
        return result(session, workbench_actions.cleanup_task,
                      task_id, previous, operation or uuid4().hex)
