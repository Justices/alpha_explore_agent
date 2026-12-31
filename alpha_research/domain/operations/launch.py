"""Runtime ownership, queue ordering, session transitions and proven process exit."""

import json
import re
from uuid import uuid4

from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from .access import check_operation, checked_task
from .boundaries import research_boundary
from .capacity import ensure_capacity, reserve_capacity, runtime_status
from .common import digest, encoded, require
from .obligations import research_partial_allowed, task_has_unsettled, task_has_unsettled_external
from .profile_state import profile_outcome, require_plan_admission
from .tasks import bump_task, queue_eligible, root_run, task_snapshot


def observe_launch(db, tid, lid):
    launch = db.one("task_execution", task_id=tid, launch_id=lid)
    current = launch and task_snapshot(db, tid)
    if not current:
        return None
    if current["launch_id"] != lid:
        return dict(task_id=tid, launch_id=lid, generation=launch["generation"], launch_status=launch["status"],
                    session_status=launch["session_status"], closed_at=launch["closed_at"], wait_status="superseded",
                    current_launch_id=current["launch_id"])
    if launch["status"] in ("starting", "running") and not db.runtime_owner()["present"]:
        current["wait_status"] = "owner_exit_unconfirmed"
    return current


def waiting_tasks(db):
    tasks = {r["task_id"]: r for r in db.rows("research_task", project_id=db.project_id, status="queued", deleted_at=None)}
    waiting = []
    if tasks:
        for l in db.rows("task_execution", task_id=list(tasks), status="queued", closed_at=None):
            t = tasks[l["task_id"]]
            if queue_eligible(db, t, l):
                waiting.append(dict(task_id=t["task_id"], launch_id=l["launch_id"], revision=t["revision"],
                                    generation=l["generation"], contract_version=t["contract_version"],
                                    slots=t["slots"], created_at=l["created_at"]))
    return sorted(waiting, key=lambda row: (row["created_at"], row["task_id"]))


def bind_runtime(db, runtime):
    require(db.holds_runtime() and runtime and runtime.strip() and db.exists("project"))
    a = db.require("platform_account")
    require(a["source_type"] == "LIVE" and a["reconciled"] and not a["stop_requested"], "P0410")
    ensure_capacity(db)
    require(not any(l["reserved_slots"] is not None for l in db.rows("task_execution", closed_at=None)), "P0411")
    return db.update("platform_account", a, runtime_id=runtime, runtime_epoch=a["runtime_epoch"] + 1,
                     changed_at=db.now())["runtime_epoch"]


def queue_receipt(db, op):
    row = db.one("research_evidence", project_id=db.project_id, owner_kind="platform_account",
                 owner_id=db.account_id, kind="queue_action", usage_key=op)
    if row:
        return dict(db.doc(row["evidence_id"]), current=runtime_status(db))


def control_queue(db, op, cmd, expected):
    require(re.fullmatch("[a-f0-9]{32}", op or "") and cmd in ("pause", "resume", "resume-queue")
            and (cmd == "pause") == (expected is None), "P0428")
    prior = queue_receipt(db, op)
    if prior:
        require(prior["command"] == cmd and prior["expected_queue_revision"] == expected, "P0409")
        return dict(prior, replayed=True)
    check_operation(db, op)
    x = db.require("platform_account")
    revision = x["queue_revision"]
    require(cmd == "pause" or x["stop_requested"] and revision == expected, "P0409")
    db.update("platform_account", x, stop_requested=cmd == "pause", queue_revision=revision+1, changed_at=db.now())
    doc = dict(command=cmd, operation_id=op, account_id=db.account_id, project_id=db.project_id,
               accepted=True, accepted_at=db.now(), expected_queue_revision=expected,
               queue_revision=revision+1, previous_queue_revision=revision)
    db.proof("platform_account", db.account_id, op, "queue_action", doc)
    return dict(doc, replayed=False, current=runtime_status(db))


def confirm_launch(db, tid, lid, runtime, epoch, lease):
    require(db.holds_runtime() and db.exists("platform_account", runtime_id=runtime, runtime_epoch=epoch), "P0411")
    l = db.require("task_execution", task_id=tid, launch_id=lid)
    require(l["reserved_slots"] is None or (l["runtime_id"], l["runtime_epoch"], l["lease_token"]) ==
            (runtime, epoch, lease), "P0411")
    observed = observe_launch(db, tid, lid)
    require(observed, "P0002")
    return dict(observed, process_id=l["process_id"])


def _activation(db, task, runtime, epoch):
    require(not task["stop_requested_at"] and task["status"] in ("queued", "running", "recovering")
            and db.exists("platform_account", runtime_id=runtime, runtime_epoch=epoch, reconciled=True, stop_requested=False))


def claim_launch(db, expected, runtime, epoch, lease):
    t = checked_task(db, expected)
    l = db.require("task_execution", task_id=t["task_id"], launch_id=expected["launch_id"])
    require(db.holds_runtime() and queue_eligible(db, t, l), "P0411")
    require(lease and runtime and runtime.strip() and epoch is not None and t["contract_version"] == RESEARCH_CONTRACT_VERSION)
    _activation(db, t, runtime, epoch)
    if t["slots"] and not db.exists("pending_capacity", task_id=t["task_id"]):
        first = next(row for row in waiting_tasks(db) if row["slots"])
        require(first["task_id"] == t["task_id"], "P0410")
    reserve_capacity(db, t)
    db.update("task_execution", l, status="starting", lease_token=lease, runtime_id=runtime,
              runtime_epoch=epoch, reserved_slots=t["slots"])
    bump_task(db, t, "queued")
    return task_snapshot(db, t["task_id"])


def _leased(db, t, expected, lease):
    require(lease)
    l = db.require("task_execution", task_id=t["task_id"], launch_id=expected["launch_id"], lease_token=lease, closed_at=None)
    require(l["session_revision"] == expected.get("session_revision"), "40001")
    require(db.holds_runtime())
    return l


def prepare_launch(db, expected, lease, pid):
    task = checked_task(db, expected)
    l = _leased(db, task, expected, lease)
    require(l["status"] == "starting" and pid and pid > 0 and l["reserved_slots"] == task["slots"]
            and queue_eligible(db, task, dict(l, status="queued")))
    _activation(db, task, l["runtime_id"], l["runtime_epoch"])
    ensure_capacity(db)
    run = root_run(db, task["task_id"])
    m = db.doc(l["manifest_id"])
    cmd, target = m["command"], m["target"]
    profile = run["mode"] == "profile"
    require(run["contract_version"] == task["contract_version"] and profile == (task["mode"] == "profile")
            and (cmd not in ("continue", "attribution") or run["mode"] == "campaign")
            and ((profile and not l["reserved_slots"] and cmd in ("start", "resume"))
                 or (not profile and l["reserved_slots"] > 0)))
    require_plan_admission(db, run)
    eid = None if profile else uuid4().hex
    status = "running" if cmd == "start" else "recovering"
    doc = {k: m[k] for k in ("task_id", "operation_id", "research_id", "command", "target", "request_id", "policy_id")}
    doc.update(execution_id=eid, runtime_id=l["runtime_id"], runtime_epoch=l["runtime_epoch"], slots=l["reserved_slots"])
    auth = db.proof("launch", l["launch_id"], "authorization", "launch_authorization", doc,
                    l["manifest_id"], task["request_sha"])
    db.update("research_run", run, status=status, stop_code=None, revision=run["revision"]+1, updated_at=db.now())
    db.update("task_execution", l, status="running", process_id=pid, started_at=db.now(), research_id=run["research_id"],
              command_kind=cmd, target_ref=target, authorization_id=auth, execution_id=eid,
              session_request_id=run["request_id"] if eid else None, session_status="prepared" if eid else None,
              session_revision=digest(encoded(doc)) if eid else None)
    bump_task(db, task, status)
    return task_snapshot(db, task["task_id"])


def _check_recovery_boundary(db, l):
    if l["command_kind"] == "batch":
        scope = db.doc(l["manifest_id"])["action"]["authorization"]
        if "settle" not in scope["steps"]:
            return
    elif l["command_kind"] != "attribution":
        return
    r = root_run(db, l["task_id"])
    match = {"batch_id": l["target_ref"]} if l["target_ref"] else {}
    if r["mode"] in ("campaign", "case", "batch") and db.exists(
            "research_batch", research_id=r["research_id"], status="completed", **match):
        research_boundary(db, r, l["launch_id"], "recovery:" + (l["target_ref"] or l["launch_id"]))


def _outcome(db, task, launch, destination, raw):
    doc = json.loads(raw)
    require(doc.get("execution_id") == launch["execution_id"] and doc.get("status") == destination
            and isinstance(doc.get("unresolved_refs"), list))
    if destination == "completed":
        require(not doc["unresolved_refs"] and not task["stop_requested_at"]
                and not task_has_unsettled(db, task["task_id"]) and not db.exists(
                    "research_batch", research_id=launch["research_id"], status=("failed", "stopped")))
    else:
        require((doc.get("reason") or "").strip())
        if destination == "partial":
            require(not doc["unresolved_refs"] and research_partial_allowed(db, task["task_id"], doc["reason"]))
    return db.proof("execution", launch["execution_id"], "outcome", "session_outcome", raw, launch["authorization_id"])


def _revision(launch, change):
    previous = launch["session_revision"]
    return dict(session_previous_revision=previous, session_revision=digest((previous + change).encode()))


def advance_session(db, expected, lease, destination, outcome):
    t = checked_task(db, expected)
    l = _leased(db, t, expected, lease)
    require(l["status"] == "running" and l["execution_id"] and l["session_outcome_id"] is None
            and (destination in ("running", "draining")) == (outcome is None))
    result = None
    if destination == "running":
        require(l["session_status"] == "prepared" and not l["session_stop_at"])
        _activation(db, t, l["runtime_id"], l["runtime_epoch"])
        ensure_capacity(db)
    elif destination == "draining":
        require(l["session_status"] == "running")
        if not t["stop_requested_at"]:
            _check_recovery_boundary(db, l)
    else:
        require(l["session_status"] == "draining")
        result = _outcome(db, t, l, destination, outcome)
    db.update("task_execution", l, session_status=destination, session_outcome_id=result, **_revision(l, destination))
    bump_task(db, t, t["status"])
    return task_snapshot(db, t["task_id"])


def stop_task(db, expected, reason):
    t = checked_task(db, expected)
    l = db.require("task_execution", task_id=t["task_id"], launch_id=expected["launch_id"], closed_at=None)
    require(reason and reason.strip() and not t["stop_requested_at"] and not l["session_outcome_id"])
    if l["status"] == "queued":
        db.update("task_execution", l, status="cancelled", closed_at=db.now())
    elif l["status"] == "running" and l["session_status"] in ("running", "draining"):
        db.update("task_execution", l, session_stop_at=db.now(), **_revision(l, "stop"))
    bump_task(db, t, "cancelled" if l["status"] == "queued" else t["status"], reason, True)
    return task_snapshot(db, t["task_id"])


def _final_status(db, t, l, doc, outcome):
    tid = t["task_id"]
    if doc["kind"] == "launch_isolation":
        return "unresolved"
    if t["mode"] == "profile":
        if t["stop_requested_at"]:
            return "stopped"
        if task_has_unsettled_external(db, tid):
            return "unresolved"
        if doc["exit_code"]:
            return "failed"
        if task_has_unsettled(db, tid):
            return "unresolved"
        return (profile_outcome(db, tid) or {}).get("task_status") or "completed"
    if not l["session_outcome_id"]:
        return "unresolved"
    if doc["exit_code"]:
        return "failed"
    if l["session_status"] == "partial" and not research_partial_allowed(db, tid, outcome.get("reason")):
        return "unresolved"
    if l["session_status"] == "completed" and (t["stop_requested_at"] or task_has_unsettled(db, tid)):
        return "unresolved"
    return l["session_status"]


def close_launch(db, expected, lease, receipt):
    t = checked_task(db, expected)
    l = _leased(db, t, expected, lease)
    doc = json.loads(receipt)
    fenced = doc.get("kind") == "launch_isolation"
    require(doc.get("kind") in ("launch_exit", "launch_isolation") and (doc.get("reason") or "").strip()
            and all(doc.get(k) == l[k] for k in ("task_id", "launch_id", "runtime_id", "runtime_epoch", "process_id")))
    if fenced:
        require(l["status"] in ("starting", "running", "execution_unknown") and (doc.get("fence_id") or "").strip())
    else:
        require(l["started_at"] and type(doc.get("exit_code")) is int)
    outcome = db.doc(l["session_outcome_id"]) or {}
    status = _final_status(db, t, l, doc, outcome)
    reason = None if status == "completed" else t["stop_reason"] or outcome.get("reason") or doc["reason"]
    proof = db.proof("launch", l["launch_id"], "closed", doc["kind"], receipt, l["manifest_id"], t["request_sha"])
    ts = db.now()
    db.update("task_execution", l, status="isolated" if fenced else "exited", isolation_id=proof if fenced else None,
              exit_receipt_id=None if fenced else proof, exited_at=None if fenced else ts, closed_at=ts)
    run = root_run(db, t["task_id"])
    db.update("research_run", run, status=status, stop_code=reason, revision=run["revision"]+1, updated_at=ts)
    bump_task(db, t, status, reason)
    return task_snapshot(db, t["task_id"])


def worker_input(db, w):
    task = db.one("research_task", project_id=db.project_id, task_id=w["task_id"], deleted_at=None,
                  stop_requested_at=None, contract_version=w["contract_version"])
    l = task and db.one("task_execution", task_id=w["task_id"], launch_id=w["launch_id"], status="running",
                        execution_id=w.get("execution_id"), research_id=w["research_id"], lease_token=w["lease"])
    if not l or l["session_status"] != "running" and task["mode"] != "profile":
        return None
    r = root_run(db, task["task_id"])
    plan = r["plan_id"] and db.require("research_plan", plan_id=r["plan_id"])
    return dict(request=db.doc(task["request_id"]), configuration=db.doc(task["configuration_id"]),
                policy=db.doc(r["policy_id"]), business_research_id=r["business_research_id"], mode=task["mode"],
                workflow=task["workflow"], slots=task["slots"], region=r["request_region"],
                expression_limit=task["expression_limit"], plan=db.doc(plan["manifest_id"]) if plan else None,
                command=l["command_kind"], target=l["target_ref"],
                scope=(db.doc(l["manifest_id"]).get("action") or {}).get("authorization"))
