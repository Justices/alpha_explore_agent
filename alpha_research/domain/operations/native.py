"""Native Super and Optimization positions, with before/after source receipts."""

from uuid import uuid4

from alpha_research.domain.optimization import expression_code, source_properties_digest
from alpha_research.state.fingerprint import fingerprint_json

from .access import authorized_run, require_active_execution
from .batch_facts import Schedule, batch_view, record_batch_dispatch, require_batch_dispatch
from .boundaries import research_boundary
from .common import Records, require
from .schedule import next_attempt


def _child_source(db, run, detail, scope):
    parent = run["parent_research_id"]
    source = db.require("alpha_result", project_id=db.project_id, research_id=parent,
                        result_id=run["source_result_id"], alpha_id=run["source_alpha_id"])
    readback = source["readback_id"]
    unit = db.require("simulation_intent", research_id=parent, unit_id=source["unit_id"],
                      readback_id=readback, kind="regular", status="READ_BACK")
    require(db.exists("dataset_subtask", research_id=parent, subtask_id=run["parent_subtask_id"],
                      dataset_id=scope["dataset_id"]))
    require(all(scope[k] == unit[k] for k in ("instrument_type", "region", "delay", "universe")))
    code = expression_code(detail.get("regular"))
    require(code and any(row.get("id") == source["alpha_id"] and row.get("settings") == detail["settings"]
                         and expression_code(row.get("regular")) == code
                         for row in db.doc(readback)["details"]))
    return readback, unit["settings_sha"]


def _freeze_source(db, run, spec, fields):
    detail = spec.get("source")
    scope = {"region": run["request_region"]}
    if run["workflow"] == "super":
        require(detail is None and fields is None)
        return None, None, scope
    require(detail and detail["id"] == run["source_alpha_id"] and detail["type"] == run["source_type"])
    require(detail["settings"]["region"] == run["request_region"])
    require((run["source_type"] == "REGULAR") == (fields is not None))
    require(spec["source_sha"] == fingerprint_json(detail) and spec["properties_sha"] == source_properties_digest(detail))
    if fields is not None:
        pool = db.require("research_evidence", project_id=db.project_id, evidence_id=fields, kind="fields",
                          owner_kind="batch", owner_id=spec["batch_id"], region=run["request_region"])
        require(1 <= pool["member_count"] <= 100)
        scope = {k: pool[k] for k in ("dataset_id", "instrument_type", "region", "delay", "universe")}
    if run["parent_research_id"] is None:
        task = db.require("research_task", project_id=db.project_id, task_id=run["task_id"])
        require(db.doc(task["configuration_id"]).get("properties_sha") == spec["properties_sha"])
        parent, settings_sha = run["request_id"], None
    else:
        parent, settings_sha = _child_source(db, run, detail, scope)
    source = str(uuid4())
    snapshot = db.proof("optimization_source", source, run["source_alpha_id"], "source_" + run["source_type"].lower(),
                        detail, parent, settings_sha, spec["source_sha"], definition=spec["properties_sha"], scope=scope)
    return source, snapshot, scope


def start_native(db: Records, worker, spec, fields):
    run = authorized_run(db, worker, "batch")
    rid, bid = run["research_id"], spec["batch_id"]
    require(run["workflow"] in ("super", "optimization") and spec["dispatch_id"].strip())
    existing = db.one("research_batch", research_id=rid, batch_id=bid)
    if existing:
        require(existing["status"] == "running" and db.doc(existing["inputs_id"]) == spec
                and fields == existing["context_id"])
        return batch_view(db, existing)
    if run["parent_research_id"] is None:
        stop = research_boundary(db, run, worker["launch_id"], "native:" + bid)
        if stop is not None:
            return {"research_stop": stop}
    schedule = Schedule(db, run)
    number = next_attempt(schedule)
    require(not any(((prior["outcome"] or {}).get("iteration_decision") or {}).get("action") == "stop"
                    for prior in schedule.positions))
    source, snapshot, scope = _freeze_source(db, run, spec, fields)
    if "scope" in spec["inputs"]:
        fixed = spec["inputs"]["scope"]
        require(fixed["region"] == run["request_region"] and fixed["instrument_type"] == "EQUITY"
                and type(fixed["delay"]) is int and fixed["delay"] in (0, 1) and fixed["universe"].strip())
        if fields:
            require(all(fixed.get(k) == v for k, v in scope.items() if k != "dataset_id"))
        scope = {k: v for k, v in fixed.items() if k != "dataset_id"}
    inputs = db.proof("batch", bid, "native", "native_inputs", spec, snapshot or run["request_id"], scope=scope)
    now = db.now()
    batch = db.insert(
        "research_batch", batch_id=bid, research_id=rid, attempt_no=number, status="running",
        revision=1, created_at=now, updated_at=now, started_at=now, native_run_id=spec["run_id"],
        platform_batch_id=spec.get("platform_batch_id"), region=run["request_region"], inputs_id=inputs,
        source_id=source, source_snapshot_id=snapshot, source_sha=spec.get("source_sha"),
        properties_sha=spec.get("properties_sha"), context_id=fields,
        pool_id=fields if run["parent_research_id"] else None,
    )
    require_active_execution(db, rid, worker["launch_id"], "dispatch", bid)
    record_batch_dispatch(db, run, batch, worker, spec["dispatch_id"], run["workflow"] + ".batch_started")
    return batch_view(db, batch)


def _before(db, batch, branch, doc):
    proposal = doc["proposal"]
    candidate = doc["candidate_sha"]
    require(candidate == fingerprint_json(proposal["payload"]))
    if branch:
        require(branch["candidate_sha"] == candidate and db.doc(branch["precheck_id"])["proposal"] == proposal)
        return
    require(batch["status"] == "running")
    key = doc["branch_id"]
    parent = db.proof("branch", key, "proposal", "optimization_proposal", proposal, batch["inputs_id"], candidate)
    check = db.proof("branch", key, "before", "source_before", doc, batch["source_snapshot_id"],
                     candidate, definition=batch["properties_sha"])
    db.insert("optimization_branch", research_id=batch["research_id"], batch_id=batch["batch_id"],
              branch_id=key, proposal_id=parent, candidate_sha=candidate,
              precheck_id=check, status="checked", revision=1)


def _after(db, batch, branch, doc):
    require(branch and branch["precheck_id"])
    if branch["aftercheck_id"]:
        require(db.doc(branch["aftercheck_id"]) == doc)
        return
    unit = db.require("simulation_intent", research_id=batch["research_id"], batch_id=batch["batch_id"],
                      branch_id=branch["branch_id"], kind="optimization", status="READ_BACK")
    readback = unit["readback_id"]
    receipt = db.require("research_evidence", evidence_id=readback, project_id=db.project_id)
    results = db.rows("alpha_result", research_id=batch["research_id"], unit_id=unit["unit_id"], readback_id=readback)
    require(len(results) == unit["member_count"] and results)
    now = db.now()
    require(receipt["observed_at"] <= now and all(a["verified_at"] <= now for a in results))
    proof = db.proof("branch", branch["branch_id"], "after", "source_after", doc,
                     readback, branch["candidate_sha"], definition=batch["properties_sha"])
    db.update("optimization_branch", branch, aftercheck_id=proof, status="verified", revision=branch["revision"] + 1)


def native_action(db: Records, worker, bid, action, doc):
    permission = {"resume": "dispatch", "after": "postprocess"}.get(action, "batch")
    run = authorized_run(db, worker, permission, bid)
    rid = run["research_id"]
    batch = db.require("research_batch", research_id=rid, batch_id=bid, status=("running", "pending"))
    require(batch["native_run_id"])
    if action == "resume":
        targeted = db.exists("task_execution", launch_id=worker["launch_id"], command_kind="batch")
        if batch["status"] == "pending" and not targeted:
            batch = db.update("research_batch", batch, status="running", reason_code=None,
                              revision=batch["revision"] + 1, updated_at=db.now())
        record_batch_dispatch(db, run, batch, worker, doc["dispatch_id"], "batch.resumed")
    elif action == "bind":
        require(batch["status"] == "running" and doc.get("platform_batch_id"))
        require(batch["platform_batch_id"] in (None, doc["platform_batch_id"]))
        batch = db.update("research_batch", batch, platform_batch_id=doc["platform_batch_id"],
                          revision=batch["revision"] + 1, updated_at=db.now())
    else:
        require_batch_dispatch(db, rid, bid, worker["launch_id"])
        require(action in ("before", "after") and run["workflow"] == "optimization")
        require(doc["source"]["id"] == run["source_alpha_id"])
        require(source_properties_digest(doc["source"]) == doc["properties_sha"] == batch["properties_sha"])
        branch = db.one("optimization_branch", research_id=rid, batch_id=bid, branch_id=doc["branch_id"])
        if action == "before":
            _before(db, batch, branch, doc)
        else:
            _after(db, batch, branch, doc)
    return batch_view(db, batch)
