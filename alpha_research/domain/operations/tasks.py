"""Task admission, immutable generation manifests and idempotent queue actions."""

import json
import re
from uuid import uuid4

from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from alpha_research.domain.research_goal import validate_goal
from alpha_research.domain.requests import MAX_NATIVE_ITERATIONS
from alpha_research.domain.simulation_limits import MAX_SLOTS
from .access import checked_task, check_operation, current_launch, execution_scope_permitted
from .common import digest, reject, require
from .obligations import research_obligation_refs, research_stop, task_has_unsettled
from .profile_state import profile_outcome
from .reviews import task_goal_facts
from .task_facts import pending_groups

TARGETED = {"batch", "prestudy", "intent"}
COMMANDS = TARGETED | {"start", "resume", "continue", "attribution"}
FLOWS = {"regular", "super", "optimization"}


def root_run(db, tid):
    return db.runs.require(task_id=tid, project_id=db.project_id, parent_research_id=None, deleted_at=None)


def _identity(task, run, lid, generation):
    return dict(task_id=task["task_id"], operation_id=task["operation_id"], launch_id=lid,
                generation=generation, research_id=run["research_id"], command_version=1,
                request_id=run["request_id"], policy_id=run["policy_id"], configuration_id=task["configuration_id"],
                contract_version=task["contract_version"])


def queue_eligible(db, t, launch):
    if (not launch or launch["status"] != "queued" or t["status"] != "queued" or t["deleted_at"]
            or t["stop_requested_at"] or t["contract_version"] != RESEARCH_CONTRACT_VERSION
            or launch["closed_at"] or launch["task_id"] != t["task_id"]
            or not db.evidence.exists(project_id=t["project_id"], evidence_id=launch["manifest_id"],
                             owner_kind="launch", owner_id=launch["launch_id"], kind="launch_manifest",
                             parent_id=t["request_id"], source_sha=t["request_sha"])):
        return False
    m = db.doc(launch["manifest_id"])
    run = db.runs.get(project_id=t["project_id"], task_id=t["task_id"], research_id=m.get("research_id"),
                 parent_research_id=None, deleted_at=None)
    cmd, target = m.get("command"), m.get("target")
    if not run or cmd not in COMMANDS or (cmd in TARGETED) != (target is not None):
        return False
    if any(m.get(key) != val for key, val in _identity(t, run, launch["launch_id"], launch["generation"]).items()):
        return False
    if launch["generation"] > 1:
        action = m.get("action") or {}
        if not action.get("action_id") or action.get("command") != cmd or action.get("target") != target:
            return False
    bound = dict(launch, research_id=run["research_id"], command_kind=cmd, target_ref=target)
    return execution_scope_permitted(db, bound, run, "bind")


def task_snapshot(db, tid):
    t = db.tasks.get(task_id=tid, project_id=db.project_id, deleted_at=None)
    launch = current_launch(db, tid) if t else None
    if not launch:
        return None
    run = root_run(db, tid)
    first = launch if launch["generation"] == 1 else db.launches.require(task_id=tid, generation=1)
    manifest = db.doc(launch["manifest_id"])
    result = {k: t[k] for k in ("task_id", "task_name", "kind", "workflow", "status", "revision",
                                "created_at", "updated_at", "mode", "stop_requested_at")}
    result.update({k: launch[k] for k in ("launch_id", "generation", "execution_id", "session_status",
                                          "session_revision", "session_stop_at", "session_outcome_id")})
    result["launch_status"] = launch["status"]
    result.update(research_id=run["research_id"], business_research_id=run["business_research_id"],
                  research_status=run["status"], operation_id=t["operation_id"], stop_reason=t["stop_reason"],
                  accepted_at=t["created_at"], request_sha256=t["request_sha"], initial_launch_id=first["launch_id"],
                  queue_eligible=queue_eligible(db, t, launch) if launch["status"] == "queued" else None,
                  slots=t["slots"], reserved_slots=None if launch["closed_at"] else launch["reserved_slots"],
                  command_kind=launch["command_kind"] or manifest.get("command"),
                  target_ref=launch["target_ref"] or manifest.get("target"),
                  contract_version=t["contract_version"], closed_at=launch["closed_at"],
                  unsettled=task_has_unsettled(db, tid), pending_groups=pending_groups(db, tid)[tid],
                  research_stop=research_stop(db, tid), goal_criteria=db.doc(t["request_id"]).get("goal_criteria"))
    if launch["session_status"] == "draining" or t["status"] == "unresolved":
        result["obligation_refs"] = research_obligation_refs(db, tid)
    if t["stop_reason"] == "REGULAR_SCOPE_UNRESOLVED":
        scope = db.evidence.get(project_id=db.project_id, owner_kind="research",
                       owner_id=run["research_id"], kind="regular_scope", usage_key="scope", parent_id=run["request_id"])
        if scope and scope["provenance"].get("blocked") is True:
            doc = db.doc(scope["evidence_id"])
            result.update(scope_issues=doc.get("unresolved") or [{"reason": "NO_ELIGIBLE_DATASET"}],
                          unexamined=doc.get("unexamined", []))
    if t["mode"] == "profile":
        result["publication"] = profile_outcome(db, tid)
    return result


def original_operation(db, op):
    t = db.tasks.get(project_id=db.project_id, operation_id=op)
    if not t:
        return {}
    result = dict(operation_id=op, accepted=True, deleted=t["deleted_at"] is not None, task_id=None)
    if not result["deleted"]:
        tid = t["task_id"]
        e = db.evidence.get(project_id=db.project_id, owner_kind="task", owner_id=tid,
                   kind="task_admission", usage_key="admission", parent_id=t["request_id"], source_sha=t["request_sha"])
        admission = db.doc(e["evidence_id"]) if e else None
        current = task_snapshot(db, tid)
        result.update(task_id=tid, initial_launch_id=current["initial_launch_id"], accepted_at=t["created_at"],
                      request_kind=(admission or {}).get("category"), admission=admission,
                      request_sha256=t["request_sha"], current=current)
    return result


def new_revision(task):
    return digest((task["revision"] + str(uuid4())).encode())


def bump_task(db, t, status, reason=None, user_stop=False):
    stop = t["stop_requested_at"] or (db.now() if user_stop else None)
    return db.tasks.update(t, status=status, revision=new_revision(t), updated_at=db.now(),
                     stop_requested_at=None if status == "queued" else stop,
                     stop_reason=None if status == "queued" else t["stop_reason"] or reason)


def rename_task(db, expected, new_name):
    t = checked_task(db, expected)
    db.tasks.update(t, task_name=new_name, updated_at=db.now(), revision=new_revision(t))
    return task_snapshot(db, t["task_id"])


def queue_generation(db, t, r, cmd, target, action=None):
    tid, lid = t["task_id"], uuid4().hex
    previous = db.launches.find(task_id=tid)
    generation = max((l["generation"] for l in previous), default=0) + 1
    require(cmd in COMMANDS and (cmd in TARGETED) == (target is not None)
            and (target is None or target.strip()) and not any(not l["closed_at"] for l in previous))
    require(cmd == "start" or any(l["command_kind"] == "start" and (
        l["session_status"] not in (None, "prepared") or t["mode"] == "profile" and l["started_at"]) for l in previous))
    manifest = dict(_identity(t, r, lid, generation), command=cmd, target=target,
                    prior_revision=t["revision"], prior_stop_reason=t["stop_reason"])
    if action is not None:
        manifest.update(action=action, accepted_at=db.now())
    mid = db.proof("launch", lid, "manifest", "launch_manifest", manifest, t["request_id"], t["request_sha"])
    launch = dict(task_id=tid, launch_id=lid, generation=generation, status="queued", manifest_id=mid)
    bound = dict(launch, research_id=r["research_id"], command_kind=cmd, target_ref=target)
    require(execution_scope_permitted(db, bound, r, "bind"), "OPERATION_CONFLICT" if cmd in ("batch", "prestudy") else "CATALOG_REJECTED")
    if action is not None:
        db.proof("task", tid, "action:" + action["action_id"], "action_receipt", {"launch_id": lid}, mid, t["request_sha"])
    db.launches.add(**launch, created_at=db.now())


def _prior(db, t, spec, identity, research_identity, policy):
    if "admission" in spec:
        prior = original_operation(db, t["operation_id"])
        original = prior.pop("admission", None)
        if not prior["deleted"]:
            require(original and {**original, "entry": None} == {**spec["admission"], "entry": None}, "OPERATION_CONFLICT")
        return dict(prior, new_admission=False)
    require(not t["deleted_at"] and all(t[k] == value for k, value in identity.items()))
    run = root_run(db, t["task_id"])
    require(all(run[k] == value for k, value in research_identity.items()) and db.raw(run["policy_id"]) == policy)
    return task_snapshot(db, t["task_id"])


def admit_research(db, spec, request_bytes, config_bytes, policy_bytes):
    req = json.loads(request_bytes)
    flow, op = req.get("workflow"), spec.get("operation_id")
    mode = req.get("mode", flow)
    optimize = req.get("optimize_selected", False)
    require(op and op.strip() and flow in FLOWS and mode != "field_prestudy"
            and spec.get("contract_version") == RESEARCH_CONTRACT_VERSION and (req.get("objective") or "").strip()
            and type(optimize) is bool and (not optimize or mode == "campaign" and not req.get("continuous")))
    require(type(spec.get("slots")) is int and 1 <= spec["slots"] <= MAX_SLOTS)
    if flow == "regular":
        require(mode in ("campaign", "case", "batch") and not req.get("max_iterations"))
        require(mode == "campaign" or not req.get("continuous"))
        require(mode != "case" or req.get("max_batches") is not None)
    else:
        require(mode == flow and type(req.get("max_iterations")) is int
                and 1 <= req["max_iterations"] <= MAX_NATIVE_ITERATIONS)
    identity = dict(workspace_id=spec["workspace_id"], layout=spec["layout"], slots=spec["slots"], mode=mode,
                    contract_version=spec["contract_version"], task_name=spec["task_name"],
                    request_sha=digest(request_bytes), configuration_sha=digest(config_bytes))
    research_identity = dict(business_research_id=spec.get("business_research_id"),
                             request_region=spec.get("region"), source_type=spec.get("source_type"))
    prior = db.tasks.get(project_id=db.project_id, operation_id=op)
    if prior:
        return _prior(db, prior, spec, identity, research_identity, policy_bytes)
    check_operation(db, op)
    if flow == "regular":
        require(req.get("diagnosis_id") is None and req.get("remedy_id") is None
                and req.get("allow_remedy_round_overrun", False) is False)
    metadata = {}
    if "goal_criteria" in req:
        try:
            validate_goal(req["goal_criteria"], optimize_selected=optimize)
        except ValueError:
            reject()
        policies = spec.get("goal_policies")
        try:
            items = json.loads(policies) if isinstance(policies, str) else policies
        except ValueError:
            reject()
        require(isinstance(items, dict) and FLOWS.issubset(items))
        metadata["goal_policies"] = policies
    tid, rid = uuid4().hex, uuid4().hex
    request = db.proof("task", tid, "request", "task_request", request_bytes, metadata=metadata)
    config = db.proof("task", tid, "configuration", "task_configuration", config_bytes, request, identity["request_sha"])
    policy = db.proof("research", rid, "policy", "research_policy", policy_bytes, config, identity["configuration_sha"])
    ts = db.now()
    common = dict(task_id=tid, project_id=db.project_id, workflow=flow, status="queued", request_id=request,
                  created_at=ts, updated_at=ts)
    t = db.tasks.add(**common, **identity, operation_id=op, configuration_id=config, kind="research",
                  revision=digest(tid.encode()), expression_limit=req.get("max_simulations"))
    run = db.runs.add(**common, **research_identity, research_id=rid, workspace_id=t["workspace_id"],
                    mode=mode, campaign_id=spec.get("campaign_id"), objective=req["objective"], policy_id=policy,
                    contract_version=t["contract_version"], revision=1, ppa=req.get("ppa_profile"),
                    continuous=req.get("continuous"), max_iterations=req.get("max_iterations"),
                    source_alpha_id=req.get("source_alpha_id"),
                    campaign_batch_limit={"case": req.get("max_batches"), "batch": 1}.get(mode))
    queue_generation(db, t, run, "start", None)
    result = task_snapshot(db, tid)
    if "admission" in spec:
        db.proof("task", tid, "admission", "task_admission", spec["admission"], request, t["request_sha"])
        result.update(new_admission=True, request_kind=spec["admission"].get("category"))
    return result


def action_receipt(db, tid, aid):
    t = db.tasks.get(project_id=db.project_id, task_id=tid)
    e = t and db.evidence.get(project_id=db.project_id, owner_kind="task", owner_id=tid,
                     kind="action_receipt", usage_key="action:" + aid, source_sha=t["request_sha"])
    if not e:
        return None
    manifest = db.doc(e["parent_id"])
    if (manifest.get("action") or {}).get("action_id") != aid:
        return None
    receipt = dict(action_id=aid, accepted=True, deleted=t["deleted_at"] is not None)
    if not receipt["deleted"]:
        l = db.launches.require(task_id=tid, manifest_id=e["parent_id"])
        receipt.update(task_id=tid, action=manifest["action"], accepted_at=manifest["accepted_at"],
                       accepted_launch_id=l["launch_id"], generation=l["generation"], command=manifest["command"],
                       target=manifest["target"], current=task_snapshot(db, tid))
    return receipt


def requeue_task(db, expected, cmd, target):
    tid, aid = expected["task_id"], expected.get("action_id")
    require(re.fullmatch("[a-f0-9]{32}", aid or "") and expected.get("launch_id") and expected.get("revision"), "PRECONDITION_REQUIRED")
    action = {k: expected.get(k) for k in ("action_id", "task_id", "launch_id", "revision", "contract_version")}
    action.update(command=cmd, target=target, version=1)
    if cmd in ("prestudy", "batch"):
        require(isinstance(expected.get("authorization"), dict), "PRECONDITION_REQUIRED")
        action["authorization"] = expected["authorization"]
    prior = action_receipt(db, tid, aid)
    if prior:
        require(prior["deleted"] or prior["action"] == action, "OPERATION_CONFLICT")
        return dict(prior, replayed=True)
    require(not expected.get("replay_only"), "DATABASE_ACCESS_DENIED")
    t = checked_task(db, expected)
    require(t["contract_version"] == RESEARCH_CONTRACT_VERSION and t["status"] != "completed"
            and not db.launches.exists(task_id=tid, closed_at=None))
    if research_stop(db, tid):
        require(t["status"] != "partial" and cmd != "continue" and research_obligation_refs(db, tid))
    run = root_run(db, tid)
    require(run["status"] != "completed")
    bump_task(db, t, "queued")
    queue_generation(db, t, run, cmd, target, action)
    receipt = action_receipt(db, tid, aid)
    return {**receipt["current"], **receipt, "replayed": False}


def task_goal(db, tid):
    task = task_snapshot(db, tid)
    return dict(task, goal_facts=task_goal_facts(db, tid)) if task else None
