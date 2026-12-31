"""Freeze a profile or diagnostic plan, then admit precisely the authorized work."""

import json
import re
from uuid import uuid4

from alpha_research.domain.field_probe_policy import (
    MAX_FIELDS_PER_PRESTUDY, MAX_PRESTUDY_DATASETS, MAX_PRESTUDY_SIMULATIONS,
)
from alpha_research.domain.simulation_limits import MAX_SLOTS
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION

from .access import check_operation
from .catalog import catalog_fresh_at
from .common import Facts, Records, digest, instant, require
from .obligations import task_has_unsettled
from .probes import diagnostic_facts, observation_availability
from .profile_state import require_plan_admission
from .tasks import queue_generation, task_snapshot

_FINAL_FAILURES = ("TASK_CHANGED", "OPERATION_CONFLICT", "TASK_REJECTED")
_ACTIVE = ("queued", "starting", "running", "recovering", "stopping")


def load_plan(db: Facts, plan_id):
    plan = db.one("research_plan", project_id=db.project_id, plan_id=plan_id)
    return dict(db.doc(plan["manifest_id"]), state_sha256=plan["plan_sha"]) if plan else {}


def record_prestudy_failure(db: Records, op, child, code):
    plan = db.one("research_plan", project_id=db.project_id, operation_id=op, kind="prestudy")
    if not plan:
        return False
    target = db.one("plan_target", project_id=db.project_id, plan_id=plan["plan_id"], operation_id=child, task_id=None)
    if not target:
        return False
    reason = code if re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", code or "") else "ADMISSION_FAILED"
    db.update("plan_target", target, reason_code=reason)
    return True


def _observations(db, tid, now):
    runs = db.rows("research_run", project_id=db.project_id, task_id=tid, columns=("research_id",))
    batches = db.rows("research_batch", research_id=[r["research_id"] for r in runs], columns=("batch_id",))
    rows = db.rows("probe_observation", batch_id=[b["batch_id"] for b in batches])
    result = []
    available = observation_availability(db, rows, now)
    for obs in sorted(rows, key=lambda o: (o["batch_id"], o["condition_sha"])):
        facts = available[obs["observation_id"]]
        reason = "CLAIM_PENDING" if facts["competing"] else "REUSABLE" if facts["cached"] else "NOT_REUSABLE"
        result.append(dict(field_id=obs["field_id"], condition_sha=obs["condition_sha"], dimension=obs["dimension"],
                           status=obs["status"], original_reason=obs["reason"], reusable=bool(facts["cached"]),
                           current_reason=reason))
    return result


def _target_receipt(db, target, now):
    tid = target["task_id"]
    receipt = dict(operation_id=target["operation_id"], dataset_id=target["dataset_id"], accepted=tid is not None,
                   max_simulations=target["simulation_limit"], deleted=target["task_deleted"])
    if target["task_deleted"]:
        return dict(**receipt, status="DELETED")
    if not tid:
        reason = target["reason_code"] or "NOT_REGISTERED"
        return dict(**receipt, status="ADMISSION_PENDING", reason=reason, can_continue=reason not in _FINAL_FAILURES)
    task = db.require("research_task", project_id=db.project_id, task_id=tid)
    launch = db.require("task_execution", task_id=tid, generation=1)["launch_id"]
    return dict(**receipt, status=task["status"], task_id=tid, launch_id=launch, initial_launch_id=launch,
                accepted_at=task["created_at"], revision=task["revision"], request_sha256=task["request_sha"],
                observations=_observations(db, tid, now))


def prestudy_receipt(db: Facts, op):
    plan = db.one("research_plan", project_id=db.project_id, operation_id=op, kind="prestudy")
    if plan:
        targets = db.rows("admitted_target", project_id=db.project_id, plan_id=plan["plan_id"])
    else:
        targets = db.rows("admitted_target", project_id=db.project_id, operation_id=op, kind="prestudy")
        if not targets:
            return {}
        plan = db.require("research_plan", project_id=db.project_id, plan_id=targets[0]["plan_id"], kind="prestudy")
    manifest, now = db.doc(plan["manifest_id"]), db.now()
    tasks = [_target_receipt(db, row, now) for row in sorted(targets, key=lambda t: t["position"])]
    receipt = dict(operation_id=op, plan_id=plan["plan_id"], group_id=plan["plan_id"], new_admission=False,
                   plan_sha256=plan["plan_sha"], ttl_days=manifest["ttl_days"], simulation_slots=plan["slots"],
                   tasks=tasks, status="ADMITTED" if all(t["accepted"] for t in tasks) else "PARTIAL")
    if plan["operation_id"] == op:
        receipt.update(gap_sha256=manifest.get("gap_sha256"), gap_target=manifest.get("gap_target"),
                       max_simulations_total=plan["total_limit"],
                       field_count=sum(len(g["field_refs"]) for g in manifest["request"]["groups"]))
    return receipt


def require_current_gap(db, doc):
    if doc.get("gap_sha256") is None:
        return
    target, plans = doc["gap_target"], doc["gap_conditions"]
    groups, scope = doc["request"]["groups"], doc["request"]["scope"]
    require(isinstance(plans, list) and plans and len(groups) == len(groups[0]["field_refs"]) == 1, "40001")
    goal = groups[0]
    field, definition = goal["field_refs"][0]
    require(field == target["field_id"] and goal["dataset_id"] == target["dataset_id"]
            and all(target.get(k) == v for k, v in scope.items()) and doc["input"]["gap_conditions"] == plans, "40001")
    account = db.require("platform_account", columns=("settings_at", "operators_at"))
    require(catalog_fresh_at(account["operators_at"], db.now(), "snapshot"), "40001")
    for entry in plans:
        require(entry["plan"]["field_id"] == field and entry["plan"]["ttl_days"] == doc["ttl_days"]
                and instant(entry["settings_at"]) == account["settings_at"]
                and instant(entry["operators_at"]) == account["operators_at"], "40001")
    facts = diagnostic_facts(db, dict(scope, field_ids=[field], conditions=plans), target["dataset_id"])
    missing = sorted(row["key"] for row in facts if row.get("current_reason") == "MISSING")
    history = [row for row in facts if row.get("definition_sha") == definition]
    require(history == doc["gap_observations"] and len(missing) == len(plans)
            and missing == sorted(goal["missing_probes"]) and set(missing) <= set(target["requested"].split(",")), "40001")


def _gap_active(db, plan_id):
    for target in db.rows("admitted_target", project_id=db.project_id, plan_id=plan_id):
        if target["task_id"] is None:
            if target["reason_code"] not in _FINAL_FAILURES:
                return True
        elif (db.exists("research_task", task_id=target["task_id"], status=_ACTIVE)
              or task_has_unsettled(db, target["task_id"])):
            return True
    return False


def _require_prestudy_authorization(db, doc):
    ttl = doc["ttl_days"]
    require(doc["input"]["allow_brain_simulation"] is True and doc["input"]["operation_id"] == doc["plan_id"]
            and doc["execution_version"] == RESEARCH_CONTRACT_VERSION and type(ttl) is int and 1 <= ttl <= 365
            and ttl == (doc["config"].get("field_diagnostics") or {}).get("ttl_days", 7)
            and doc["probe_contract"] == "deterministic_field_probes_v1")
    require_current_gap(db, doc)
    if doc.get("gap_sha256") is None:
        return
    target = dict(doc["gap_target"])
    requested = set(target.pop("requested").split(","))
    for previous in db.rows("research_plan", project_id=db.project_id, kind="prestudy"):
        other = dict(db.doc(previous["manifest_id"]).get("gap_target") or {})
        probes = other.pop("requested", "").split(",")
        if target == other and requested.intersection(probes):
            require(not _gap_active(db, previous["plan_id"]), "40001")


def _freeze_targets(db, doc):
    profile = doc["kind"] == "profile"
    scopes, datasets = set(), set()
    members = total = 0
    for pos, goal in enumerate(doc["targets"]):
        operation, quota = goal.get("operation_id"), goal.get("simulation_limit")
        source = db.require("research_evidence", project_id=db.project_id, evidence_id=goal["input_id"],
                            owner_kind="plan", owner_id=doc["plan_id"], kind=("datasets", "fields"),
                            usage_key=goal["source"])
        if profile:
            require(operation is None and quota is None)
        else:
            require(operation and operation != doc["plan_id"])
            check_operation(db, operation)
            count = source["member_count"]
            require(source["kind"] == "fields" and source["instrument_type"] == "EQUITY" and source["delay"] == 1
                    and source["region"] and source["universe"] and goal["dataset_id"] == source["dataset_id"]
                    and count and type(quota) is int and 1 <= quota <= 12 * count)
            members += count
            total += quota
            scopes.add((source["region"], source["universe"]))
            datasets.add(source["dataset_id"])
        db.insert("plan_target", project_id=db.project_id, plan_id=doc["plan_id"], position=pos,
                  target_id=goal["target_id"], dataset_id=goal.get("dataset_id"), input_id=source["evidence_id"],
                  operation_id=operation, simulation_limit=quota)
    if not profile:
        require(total == doc["total_limit"] and members <= MAX_FIELDS_PER_PRESTUDY and len(scopes) == 1 and len(datasets) == len(doc["targets"]))


def save_plan(db: Records, raw):
    doc = json.loads(raw)
    plan_id, sha = doc["plan_id"], digest(raw)
    prior = load_plan(db, plan_id)
    if prior:
        require(prior["state_sha256"] == sha)
        return prior
    check_operation(db, plan_id)
    require(doc["kind"] in ("profile", "prestudy") and isinstance(doc["targets"], list))
    if doc["kind"] == "prestudy":
        require(1 <= len(doc["targets"]) <= MAX_PRESTUDY_DATASETS
                and type(doc.get("slots")) is int and 1 <= doc["slots"] <= MAX_SLOTS
                and type(doc.get("total_limit")) is int and 1 <= doc["total_limit"] <= MAX_PRESTUDY_SIMULATIONS)
        _require_prestudy_authorization(db, doc)
    else:
        require(doc.get("status") == "UNRESOLVED" or doc.get("status") in ("READY", "PARTIAL") and doc["targets"])
        require(doc.get("configuration_sha") and doc.get("total_limit") is None and doc.get("slots") is None)
        require(all(type(n) is int and n > 0 for n in (doc["model"]["budget"].get(k)
                    for k in ("max_model_calls", "max_reported_tokens"))))
    request = db.proof("plan", plan_id, "request", "plan_request", doc["request"])
    manifest = db.proof("plan", plan_id, "manifest", doc["kind"] + "_manifest", raw, request, sha)
    budget = doc.get("model", {}).get("budget", {})
    db.insert("research_plan", project_id=db.project_id, plan_id=plan_id, operation_id=plan_id, kind=doc["kind"],
              request_id=request, manifest_id=manifest, plan_sha=sha, target_count=len(doc["targets"]),
              total_limit=doc.get("total_limit"), slots=doc.get("slots"), preview_status=doc.get("status"),
              profile_configuration_sha=doc.get("configuration_sha"), profile_call_limit=budget.get("max_model_calls"),
              profile_token_limit=budget.get("max_reported_tokens"))
    _freeze_targets(db, doc)
    return dict(doc, state_sha256=sha)


def _require_catalog(db, plan_id, input_id):
    filters = dict(evidence_id=input_id) if input_id else {}
    inputs = db.rows("research_evidence", project_id=db.project_id, owner_kind="plan", owner_id=plan_id,
                     kind=("datasets", "fields"), **filters)
    now = db.now()
    account = db.require("platform_account", columns=("settings_at",))
    require(inputs and catalog_fresh_at(account["settings_at"], now, "snapshot"), "40001")
    for source in inputs:
        key = source["source_catalog_id"]
        catalog = db.one("platform_catalog", kind=source["kind"], catalog_id=key, columns=("observed_at",))
        require(catalog and catalog["observed_at"] == source["observed_at"]
                and catalog_fresh_at(catalog["observed_at"], now, "snapshot"), "40001")
        if source["kind"] == "fields":
            current = db.one("current_dataset", dataset_key=key)
            require(current and current["source_consistent"]
                    and catalog_fresh_at(current["datasets_at"], now, "snapshot"), "40001")


def _admit_profile(db, plan, manifest, task, doc):
    plan_id, workflow = plan["plan_id"], task["workflow"]
    partial = doc.get("accept_partial")
    require(plan["profile_task_id"] is None and isinstance(manifest.get("items"), list)
            and workflow in ("data_cognition", "research_cognition") and doc.get("workflow") == workflow
            and doc.get("operation_id") == doc.get("profile_plan_id") == plan_id
            and doc.get("allow_model_call") is True and type(partial) is bool
            and plan["preview_status"] != "UNRESOLVED" and (partial or plan["preview_status"] == "READY")
            and task["configuration_sha"] == plan["profile_configuration_sha"])
    admission = dict(version=1, category="profile", input={k: v for k, v in doc.items() if k != "plan_id"})
    if workflow == "research_cognition":
        admission.update(category=workflow, input=doc["original_input"])
    db.proof("task", plan_id, "admission", "task_admission", admission, task["request_id"], task["request_sha"])
    db.update("research_plan", plan, profile_task_id=plan_id, accept_partial=partial, allow_model_call=True)


def _replayed_admission(db, task, tid, request_sha, workspace):
    require(task["task_id"] == tid and task["request_sha"] == request_sha and task["workspace_id"] == workspace)
    if task["deleted_at"] is not None:
        return dict(operation_id=task["operation_id"], accepted=True, deleted=True, task_deleted=True, new_admission=False)
    launch = db.require("task_execution", task_id=tid, generation=1)
    return dict(task_snapshot(db, tid), new_admission=False, launch_id=launch["launch_id"])


def accept_plan(db: Records, request_bytes, config_bytes, workspace, version_no):
    require(version_no == RESEARCH_CONTRACT_VERSION)
    doc = json.loads(request_bytes)
    request_sha, config_sha = digest(request_bytes), digest(config_bytes)
    plan_id = doc["plan_id"]
    plan = db.require("research_plan", project_id=db.project_id, plan_id=plan_id, plan_sha=doc["plan_sha256"])
    manifest = db.doc(plan["manifest_id"])
    profile = plan["kind"] == "profile"
    if profile:
        flow, mode = manifest.get("workflow", "data_cognition"), "profile"
        op, tid, input_id, quota = plan_id, plan_id, plan["manifest_id"], None
        first = db.require("plan_target", plan_id=plan_id, position=0)
        region = db.require("research_evidence", evidence_id=first["input_id"])["region"]
    else:
        require(plan["kind"] == "prestudy")
        target = db.require("plan_target", plan_id=plan_id, target_id=doc["target_id"])
        flow, mode = "regular", "field_prestudy"
        op, tid = target["operation_id"], target["task_id"] or str(uuid4())
        input_id, quota = target["input_id"], target["simulation_limit"]
        region = db.require("research_evidence", evidence_id=input_id)["region"]
    prior = db.one("research_task", project_id=db.project_id, operation_id=op)
    if prior:
        return _replayed_admission(db, prior, tid, request_sha, workspace)
    if not profile:
        require(target["task_id"] is None and target["reason_code"] not in _FINAL_FAILURES
                and manifest["config_sha256"] == config_sha and manifest["config"] == json.loads(config_bytes)
                and manifest["execution_version"] == version_no and manifest["input"]["allow_brain_simulation"] is True,
                "40001")
        require_current_gap(db, manifest)
    _require_catalog(db, plan_id, None if profile else input_id)
    request = db.proof("task", tid, "request", plan["kind"] + "_authorization", request_bytes,
                       plan["manifest_id"], plan["plan_sha"])
    config = db.proof("task", tid, "configuration", "task_configuration", config_bytes, request, request_sha)
    now = db.now()
    common = dict(project_id=db.project_id, task_id=tid, workspace_id=workspace, workflow=flow, mode=mode,
                  request_id=request, status="queued", contract_version=version_no, created_at=now, updated_at=now)
    task = db.insert("research_task", **common, layout="shared", operation_id=op, request_sha=request_sha,
                     configuration_sha=config_sha, configuration_id=config, kind=plan["kind"], input_id=input_id,
                     slots=plan["slots"] or 0, revision=request_sha, expression_limit=quota)
    if profile:
        _admit_profile(db, plan, manifest, task, doc)
    else:
        db.update("plan_target", target, task_id=tid, reason_code=None)
    run = db.insert("research_run", **common, research_id=str(uuid4()), business_research_id=mode + ":" + op,
                    policy_id=config, revision=1, plan_id=plan_id, request_region=region,
                    campaign_batch_limit=None if profile else 1)
    require_plan_admission(db, run)
    queue_generation(db, task, run, "start", None)
    return dict(task_snapshot(db, tid), new_admission=True)
