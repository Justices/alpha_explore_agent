"""Narrow evidence exports and explicit task deletion with separate cleanup receipts."""

from collections import defaultdict

from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION

from .access import checked_task
from .reviews import assessments
from .common import Facts, Records, require
from .obligations import task_has_unsettled_external
from .tasks import original_operation

_EXPORTABLE = ("profile_body", "readback", "batch_dispatch", "attribution_result",
               "qualification", "generation_complete", "probe_plan")
_ACTIVE = ("running", "recovering", "execution_unknown")


def operation_receipt(db: Facts, op):
    receipt = original_operation(db, op)
    if not receipt:
        return dict(operation_id=op, accepted=False)
    return {k: v for k, v in receipt.items() if k != "admission"}


def _exportable(db, proof):
    eid, kind = proof["evidence_id"], proof["kind"]
    if kind == "profile_body":
        return db.exists("data_profile", body_id=eid)
    runs = [r["research_id"] for r in db.rows("visible_run", project_id=db.project_id, columns=("research_id",))]
    if kind == "readback":
        return db.exists("simulation_intent", research_id=runs, readback_id=eid)
    if kind in ("batch_dispatch", "attribution_result"):
        return db.exists("research_event", research_id=runs, proof_id=eid)
    if kind == "qualification":
        return bool(assessments(db, research_id=runs, audit_id=eid, columns=("review_id",)))
    if kind == "generation_complete":
        return db.exists("research_batch", research_id=runs, generation_id=eid)
    if kind == "probe_plan":
        obs = db.rows("probe_observation", plan_id=eid, columns=("batch_id",))
        return db.exists("research_batch", research_id=runs, batch_id=[o["batch_id"] for o in obs])
    return False


def export_record(db: Facts, evidence_id):
    proof = db.one("research_evidence", project_id=db.project_id, evidence_id=evidence_id, kind=_EXPORTABLE)
    if proof and _exportable(db, proof):
        return dict(body=db.raw(evidence_id), bytes_sha=proof["bytes_sha"])
    return None


def can_delete(task, launch, unsettled):
    return (task["status"] not in _ACTIVE and launch["status"] in ("queued", "exited", "isolated", "cancelled")
            and task["contract_version"] == RESEARCH_CONTRACT_VERSION and not unsettled)


def remove_task(db: Records, expected):
    task = checked_task(db, expected)
    tid = task["task_id"]
    launch = db.require("task_execution", launch_id=expected["launch_id"], task_id=tid)
    require(expected.get("confirm") is True and can_delete(task, launch, task_has_unsettled_external(db, tid)))
    now = db.now()
    for active in db.rows("task_execution", task_id=tid, closed_at=None):
        require(active["status"] == "queued")
        db.update("task_execution", active, status="cancelled", closed_at=now)
    for run in db.rows("research_run", task_id=tid, project_id=db.project_id, deleted_at=None):
        db.update("research_run", run, deleted_at=now, deleted_revision=run["revision"], deletion_reason="user_confirmed")
    db.update("research_task", task, status="deleted", deleted_at=now, deleted_revision=task["revision"],
              deleted_launch_id=expected["launch_id"], cleanup_status="pending", updated_at=now)
    return dict(task_id=tid, status="deleted", cleanup="pending", cleanup_id=None)


def _release_group(db, task, retention, sha, artifacts):
    """Every reference to a shared body must be approved in the same transaction."""
    tid = task["task_id"]
    blob = db.require("evidence_blob", retention_key=retention, bytes_sha=sha,
                      columns=("account_id", "retention_key", "bytes_sha"))
    for artifact in artifacts:
        eid = artifact["evidence_id"]
        require(artifact["kind"] == "task_artifact" and artifact["owner_kind"] == "task" and artifact["owner_id"] == tid
                and artifact["project_id"] == db.project_id
                and not db.exists("research_event", stream_kind="artifact_purge", stream_id=eid))
        approval = db.proof("task", tid, eid, "artifact_release", {"task_id": tid, "id": eid, "artifact_id": eid},
                            source_digest=sha, canonical=task["deleted_revision"])
        db.insert("research_event", event_id="purge:" + eid, stream_kind="artifact_purge", stream_id=eid, seq=1,
                  kind="task.artifact_purged", task_id=tid, operation_id=approval, proof_id=approval,
                  occurred_at=db.now(), event_sha=sha, details={})
    for artifact in artifacts:
        db.delete("research_evidence", artifact)
    db.delete("evidence_blob", blob)


def _cleanup_result(db, task):
    tid = task["task_id"]
    if task["cleanup_status"] in ("retained", "failed"):
        return "pending", None
    require(task["cleanup_status"] == "pending")
    if task_has_unsettled_external(db, tid):
        return "retained", "UNSETTLED_EXTERNAL"
    retention = "task:" + tid
    try:
        with db.savepoint():
            groups = defaultdict(list)
            for ref in db.rows("research_evidence", retention_key=retention):
                groups[ref["bytes_sha"]].append(ref)
            for sha, refs in groups.items():
                _release_group(db, task, retention, sha, refs)
            if db.exists("evidence_blob", retention_key=retention):
                return "retained", "EXCLUSIVE_CONTENT_REMAINS"
    except CatalogStorageError as exc:
        if exc.sqlstate in ("23503", "23514"):
            return "retained", "PROTECTED_CONTENT"
        if (exc.sqlstate or "").startswith("22"):
            return "failed", "UNREADABLE_ARTIFACT"
        raise
    return "completed", None


def cleanup_task(db: Records, tid, previous, operation):
    task = db.require("research_task", project_id=db.project_id, task_id=tid)
    require(task["deleted_at"] and task["deleted_revision"] and operation)
    if task["cleanup_id"] and db.exists("research_evidence", project_id=db.project_id, evidence_id=task["cleanup_id"],
                                        kind="task_cleanup", owner_kind="task", owner_id=tid, usage_key=operation,
                                        parent_id=previous):
        return dict(task_id=tid, cleanup=task["cleanup_status"], cleanup_id=task["cleanup_id"],
                    reason=task["retention_reason"])
    require(task["cleanup_id"] == previous and task["cleanup_status"] != "completed", "40001")
    state, reason = _cleanup_result(db, task)
    proof = db.proof("task", tid, operation, "task_cleanup", dict(state=state, reason=reason),
                     previous, task["deleted_revision"])
    saved = db.require("research_evidence", evidence_id=proof, project_id=db.project_id)
    db.update("research_task", task, cleanup_id=proof, cleanup_status=state, retention_reason=reason)
    history = db.rows("research_event", stream_kind="task_cleanup", stream_id=tid, columns=("seq",))
    seq = max((row["seq"] for row in history), default=0) + 1
    db.insert("research_event", event_id="cleanup:" + proof, stream_kind="task_cleanup", stream_id=tid,
              seq=seq, kind="task.cleanup", task_id=tid, operation_id=operation, proof_id=proof,
              occurred_at=saved["observed_at"], event_sha=saved["bytes_sha"], details={}, status=state, reason_code=reason)
    return dict(task_id=tid, cleanup=state, cleanup_id=proof, reason=reason)
