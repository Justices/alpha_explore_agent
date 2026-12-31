"""Bind a worker to the authorized command, lease, target and evidence of this generation."""

from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from .batch_facts import batch_attribution_outstanding, campaign_is_continuous
from .common import reject, require
from .obligations import research_obligation_refs, research_stop
from .profile_state import require_plan_admission
from .recovery_scope import authorized_child_target, recovery_authorizations


OPERATIONS = {"model", "postprocess", "tag", "review", "batch", "publish", "charge", "submit",
              "attribution", "reconcile", "probe", "dispatch", "settle"}
FULL_COMMANDS = {"start", "resume", "continue"}
ACTIVE = {"running", "recovering"}


def check_operation(db, op):
    require(isinstance(op, str) and op.strip())
    if (any(db.exists(relation, operation_id=op) for relation in ("research_task", "research_plan", "plan_target"))
            or db.exists("research_evidence", kind=("queue_action", "group_disposition"), usage_key=op)):
        reject("P0409")


def current_launch(db, tid):
    return max(db.rows("task_execution", task_id=tid), key=lambda l: l["generation"], default=None)


def checked_task(db, expected):
    t = db.require("research_task", project_id=db.project_id, task_id=expected["task_id"], deleted_at=None)
    require(t["contract_version"] == expected.get("contract_version"))
    current = current_launch(db, t["task_id"]) or {}
    require(t["revision"] == expected.get("revision") and current.get("launch_id") == expected.get("launch_id"), "40001")
    return t


def _bind_full(db, launch, run):
    command, rid = launch["command_kind"], run["research_id"]
    if command == "start":
        return not any(prev["generation"] < launch["generation"] and prev["authorization_id"]
                       and (prev["session_status"] != "prepared" or not prev["execution_id"])
                       and prev["command_kind"] in FULL_COMMANDS
                       for prev in db.rows("task_execution", task_id=launch["task_id"], research_id=rid))
    if run["mode"] == "campaign":
        scope = db.one("research_evidence", project_id=run["project_id"], owner_kind="research", owner_id=rid,
                       kind="regular_scope", usage_key="scope", parent_id=run["request_id"])
        if scope and scope["provenance"].get("blocked") is True:
            return False
        if command == "continue":
            return (not campaign_is_continuous(db, rid) and run["campaign_batch_limit"] is None
                    and db.doc(run["request_id"]).get("optimize_selected", False) is False
                    and all(d["attempt_limit"] is None for d in db.rows("dataset_subtask", research_id=rid)))
    return command == "resume" and run["mode"] in ("campaign", "profile")


def _target(db, launch):
    doc = db.doc(launch["manifest_id"]) or {}
    return (doc.get("action") or {}).get("authorization") or {}


def _target_permitted(db, launch, run, operation, bid, intent):
    target = _target(db, launch)
    if not target or target.get("batch_id") != launch["target_ref"]:
        return False
    if operation == "bind":
        return any(item["action"] == launch["command_kind"] and item["target"] == target
                   for item in recovery_authorizations(db, launch["task_id"]))
    if (bid != launch["target_ref"] or run["research_id"] != target.get("research_id")
            or run["research_id"] not in (launch["research_id"], authorized_child_target(db, launch))):
        return False
    steps = target.get("steps", [])
    if operation in ("dispatch", "postprocess"):
        return ({"reconcile", "settle"}.issubset(steps)
                or (operation == "dispatch" and steps == ["settle"] and run["parent_research_id"] is not None))
    return operation in steps and (intent is None or any(
        g.get("intent_id") == intent for g in target.get("groups", [])))


def execution_scope_permitted(db, launch, run, operation, bid=None, intent=None):
    tid, cmd, rid = launch["task_id"], launch["command_kind"], run["research_id"]
    if operation == "bind" and research_stop(db, tid):
        if cmd in ("start", "continue") or run["status"] == "partial" or not research_obligation_refs(db, tid):
            return False
    if cmd in FULL_COMMANDS:
        return _bind_full(db, launch, run) if operation == "bind" else (
            operation != "probe" or run["workflow"] == "regular")
    if cmd in ("batch", "prestudy"):
        return _target_permitted(db, launch, run, operation, bid, intent)
    if rid != launch["research_id"]:
        return False
    if cmd == "attribution":
        return run["mode"] == "campaign" and (operation in ("attribution", "reconcile")
            or operation == "bind" and any(b["attribution_status"] and batch_attribution_outstanding(db, b["batch_id"])
                                            for b in db.rows("research_batch", research_id=rid, status="completed")))
    if cmd != "intent" or (operation != "bind" and (
            operation not in ("submit", "reconcile") or intent != launch["target_ref"] or not bid)):
        return False
    unit = db.one("simulation_intent", research_id=rid, intent_id=launch["target_ref"])
    return bool(unit and (bid is None or unit["batch_id"] == bid)
                and (intent is None or unit["intent_id"] == intent)
                and unit["status"] in ("POSTING", "OUTCOME_UNKNOWN", "RESPONSE_RECEIVED", "READ_BACK")
                and any(t["status"] != "TERMINAL_FAILURE"
                        for t in db.rows("submission_attempt", intent_id=unit["intent_id"])))


def recovery_step_permitted(db, launch, rid, step, uid, ordinal):
    if launch["command_kind"] in FULL_COMMANDS:
        return True
    if launch["command_kind"] not in ("batch", "prestudy"):
        return False
    target = _target(db, launch)
    steps = target.get("steps", [])
    if step not in steps or target.get("research_id") != rid:
        return False
    unit = db.one("simulation_intent", unit_id=uid, research_id=rid, batch_id=launch["target_ref"], status="READ_BACK")
    if not unit:
        return False
    batch = db.require("research_batch", research_id=rid, batch_id=unit["batch_id"])
    if "settle" not in steps and target.get("batch_revision") != batch["revision"]:
        return False
    result = db.one("alpha_result", research_id=rid, unit_id=uid, readback_id=unit["readback_id"], member_no=ordinal)
    expr = db.one("research_expression", research_id=rid, unit_id=uid, member_no=ordinal)
    if not result or not expr:
        return False
    for group in target.get("groups", []):
        if any(group.get(k) != unit[k] for k in ("dispatch_id", "group_sha", "unit_id", "intent_id", "branch_id")):
            continue
        if group.get("attempt_id") != result["attempt_id"]:
            continue
        for member in group.get("members", []):
            if member.get("member_no") == ordinal and member.get("key_sha") == expr["key_sha"]:
                return ((group.get("readback_id") is None and "reconcile" in steps)
                        or (group.get("unit_revision") == unit["revision"]
                            and group.get("readback_id") == result["readback_id"]
                            and member.get("result_id") == result["result_id"]
                            and member.get("alpha_id") == result["alpha_id"]))
    return False


def require_active_execution(db, research_id, launch_id, operation, bid=None, intent=None):
    require(operation in OPERATIONS)
    checking = operation == "reconcile"
    account = db.require("platform_account", columns=("runtime_id", "runtime_epoch", "stop_requested", "reconciled"))
    require(account["runtime_id"] and (checking or account["reconciled"] and not account["stop_requested"]))
    run = db.require("research_run", research_id=research_id, project_id=db.project_id, deleted_at=None)
    task = db.require("research_task", project_id=db.project_id, task_id=run["task_id"], deleted_at=None)
    require(task["status"] in ACTIVE and (checking or task["stop_requested_at"] is None))
    launch = db.one("task_execution", task_id=run["task_id"], closed_at=None)
    require(launch and launch["status"] == "running" and launch["authorization_id"]
            and (launch_id is None or launch["launch_id"] == launch_id)
            and (checking or launch["session_stop_at"] is None) and launch["reserved_slots"] == task["slots"]
            and all(launch[k] == account[k] for k in ("runtime_id", "runtime_epoch")))
    root = db.require("research_run", project_id=db.project_id, research_id=launch["research_id"], deleted_at=None)
    require(root["research_id"] in (run["research_id"], run["parent_research_id"])
            and root["contract_version"] == task["contract_version"] == run["contract_version"] == RESEARCH_CONTRACT_VERSION)
    if not checking:
        require(all(r["status"] in ACTIVE and r["stop_code"] is None for r in (run, root)))
    if task["mode"] == "profile":
        require(launch["reserved_slots"] == 0 and launch["execution_id"] is None
                and run["mode"] == "profile" and operation in ("model", "reconcile"))
        require_plan_admission(db, root)
    else:
        require(launch["reserved_slots"] >= 1 and launch["session_status"] == "running")
    require(execution_scope_permitted(db, launch, run, operation, bid, intent))
    return run, launch


def authorized_run(db, worker, operation, bid=None, intent=None):
    require(worker.get("launch_id") and worker.get("research_id"))
    run, launch = require_active_execution(db, worker["research_id"], worker["launch_id"], operation, bid, intent)
    require(worker.get("task_id") == run["task_id"] and worker.get("lease") == launch["lease_token"]
            and worker.get("execution_id") == launch["execution_id"]
            and worker.get("contract_version") == run["contract_version"])
    return run
