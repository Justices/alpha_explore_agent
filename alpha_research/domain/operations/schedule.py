"""Freeze Regular scope, allocate positions and witness continuation decisions."""

import json
from collections import defaultdict
from operator import itemgetter
from uuid import uuid4

from .access import authorized_run
from .batch_facts import Schedule, batch_view, batch_views, charged_expressions
from .boundaries import research_boundary
from .common import Facts, Records, require, wire
from .obligations import research_stop


def _scope(db, run):
    return db.one("research_evidence", project_id=db.project_id, owner_kind="research",
                  owner_id=run["research_id"], usage_key="scope", kind="regular_scope",
                  parent_id=run["request_id"])


def regular_scope_input(db: Records, worker):
    run = authorized_run(db, worker, "batch")
    require(run["mode"] in ("campaign", "case", "batch"))
    proof = _scope(db, run)
    return {"request": db.doc(run["request_id"]), "saved": db.doc(proof["evidence_id"]) if proof else None}


def _verify_items(db, run, request, plan):
    rid = run["research_id"]
    catalogs = db.rows("research_evidence", project_id=db.project_id, owner_kind="research",
                       owner_id=rid, kind="datasets", selection_mode="FULL")
    if not plan["items"]:
        require(run["mode"] == "campaign" and request.get("dataset_ids") is None and plan.get("catalogs"))
        require(catalogs and all(c["member_count"] == 0 for c in catalogs))
        db.proof("research", rid, "no-dataset", "empty_scope",
                 {"research_id": rid, "reason": "NO_ELIGIBLE_DATASET", "datasets": []}, run["request_id"])
        return
    supports = {c["evidence_id"]: c for c in catalogs}
    require(supports)
    members = {(m["evidence_id"], m["member_key"]) for m in db.rows(
        "evidence_member", evidence_id=list(supports), columns=("evidence_id", "member_key"))}
    for item in plan["items"]:
        support = supports.get(item["support_id"])
        require(support and (item["support_id"], item["dataset_id"]) in members)
        require(item["region"] == support["region"] == run["request_region"])
        require(item["delay"] == support["delay"] == 1 and item["universe"] == support["universe"])
        require(item.get("category") and item["category"].strip())
        require(request.get("universe") is None or item["universe"] == request["universe"])
        require(request.get("dataset_ids") is None or item["dataset_id"] in request["dataset_ids"])


def save_regular_scope(db: Records, worker, plan_bytes):
    run = authorized_run(db, worker, "batch")
    rid = run["research_id"]
    request = db.doc(run["request_id"])
    plan = json.loads(plan_bytes)
    require(run["mode"] in ("campaign", "case", "batch") and run["status"] != "completed")
    require(isinstance(plan, dict) and plan.get("research_id") == rid)
    require(isinstance(plan.get("items"), list) and isinstance(plan.get("unresolved"), list))
    require(not (plan["items"] and plan["unresolved"]))
    require(db.exists("research_evidence", project_id=db.project_id, evidence_id=plan["settings_id"],
                      kind="settings", selection_mode="FULL", owner_kind="research", owner_id=rid,
                      usage_key="scope-settings"))
    require(not db.exists("research_batch", research_id=rid))
    proof = db.proof("research", rid, "scope", "regular_scope", plan_bytes, run["request_id"],
                     metadata={"blocked": not plan["items"]})
    if plan["unresolved"]:
        return plan
    _verify_items(db, run, request, plan)
    if run["mode"] == "campaign":
        subtasks = {}
        for index, item in enumerate(plan["items"]):
            dataset = item["dataset_id"]
            if dataset not in subtasks:
                sub = str(uuid4())
                db.insert("dataset_subtask", subtask_id=sub, research_id=rid, dataset_id=dataset,
                          position=len(subtasks), status="active", attempt_limit=request.get("max_batches"),
                          admission_id=proof, revision=1)
                subtasks[dataset] = sub
            db.insert("research_combination", research_id=rid, subtask_id=subtasks[dataset],
                      dataset_id=dataset, combination_id=str(uuid4()), item_index=index,
                      instrument_type="EQUITY", region=run["request_region"], delay=1,
                      universe=item["universe"], category_id=item["category"], support_id=item["support_id"])
    return plan


def task_batches(db: Facts, tid, page_offset, page_limit):
    run = db.one("visible_run", project_id=db.project_id, task_id=tid, parent_research_id=None)
    if not run:
        return None
    require(page_offset >= 0 and page_limit >= 0)
    schedule = Schedule(db, run)
    page = schedule.positions[page_offset:page_offset + min(page_limit, 500)]
    datasets = [{"dataset_id": d["dataset_id"], "attempt_limit": d["attempt_limit"],
                 "expected_visits": schedule.expected(sub), "status": d["status"], "reason": d["reason"]}
                for sub, d in schedule.datasets.items()]
    return {"research_id": run["research_id"], "rows": batch_views(db, schedule, page), "datasets": datasets}


def effective_continuation(db: Facts, schedule):
    run = schedule.run
    if not schedule.continuous or run["stop_code"] or run["status"] not in ("running", "recovering"):
        return False
    if research_stop(db, run["task_id"]) is not None:
        return False
    task = db.one("research_task", task_id=run["task_id"], status=("running", "recovering"),
                  stop_requested_at=None)
    account = db.one("platform_account", reconciled=True, stop_requested=False, columns=("runtime_id", "runtime_epoch"))
    return bool(task and account and account["runtime_id"]) and db.exists(
        "task_execution", task_id=run["task_id"], research_id=run["research_id"],
        command_kind=("start", "resume", "continue"), status="running", session_status="running",
        session_stop_at=None, runtime_id=account["runtime_id"], runtime_epoch=account["runtime_epoch"],
        reserved_slots=task["slots"])


def _choice(schedule, sub):
    choices = schedule.choices[sub]
    return choices[len(schedule.visits[sub]) % len(choices)]


def _next(schedule, number, per_dataset, continuing):
    cap = schedule.run["campaign_batch_limit"]
    if cap is not None and number > cap:
        return None
    if not per_dataset and number <= len(schedule.combinations):
        return next((c for c in schedule.combinations.values() if c["item_index"] == number - 1), None)
    if not (per_dataset or continuing):
        return None
    available = []
    for sub in schedule.active:
        dataset = schedule.datasets[sub]
        limit = dataset["attempt_limit"]
        visits = len(schedule.visits[sub])
        if (limit is None and continuing) or (limit is not None and visits < limit):
            # Continuous rounds start *after* the complete initial coverage, which may be uneven.
            previous = visits - len(schedule.choices[sub]) if limit is None else visits
            available.append((previous, dataset["position"], sub))
    return _choice(schedule, min(available)[2]) if available else None


def _isolated(db, rid, launch):
    calls = db.rows("model_call", research_id=rid, status=("UNKNOWN", "IN_FLIGHT"),
                    columns=("dataset_id", "launch_id"))
    closed = {l["launch_id"] for l in db.rows("task_execution", columns=("launch_id", "closed_at"))
              if l["closed_at"] and l["launch_id"] != launch}
    return sorted({c["dataset_id"] for c in calls if c["dataset_id"] and c["launch_id"] in closed})


def _continuation_window(db, schedule, launch):
    rid = schedule.run["research_id"]
    prior = len(schedule.positions)
    coverage = len(schedule.combinations)
    width = len(schedule.active)
    units = db.rows("simulation_intent", research_id=rid, kind="regular", status="READ_BACK",
                    batch_id=[b["batch_id"] for b in schedule.positions[-coverage:]],
                    columns=("batch_id", "readback_id", "group_key"))
    proofs = defaultdict(list)
    for unit in sorted(units, key=itemgetter("group_key")):
        proofs[unit["batch_id"]].append(unit["readback_id"])
    recent = [{
        "attempt_no": b["attempt_no"], "batch_id": b["batch_id"], "status": b["status"],
        "started_at": b["started_at"], "reason_code": b["reason_code"],
        "dataset_id": schedule.datasets[b["subtask_id"]]["dataset_id"], "proofs": proofs[b["batch_id"]],
    } for b in schedule.positions[-coverage:]]
    isolated = _isolated(db, rid, launch)
    blocked = [b for b in recent[-width:] if b["dataset_id"] not in isolated]
    interruption = "unresolved model call intent; explicit reconciliation required"
    recovery = (
        prior > coverage and isolated and blocked
        and all(b["status"] == "failed" and b["started_at"] is None and b["reason_code"] == interruption
                for b in blocked)
        and any(b["status"] == "completed" for b in schedule.positions)
        and all(b["settled_at"] is not None for b in schedule.positions)
        and db.exists("research_evidence", owner_kind="research", owner_id=rid,
                      kind="continuation_checkpoint", usage_key=str(prior - width))
        and not any(e["dispatch_id"] for e in db.rows("research_event", research_id=rid, launch_id=launch,
                                                      columns=("dispatch_id",)))
    )
    return wire({
        "after_attempt": prior, "recent": recent,
        "pending": [b["batch_id"] for b in schedule.positions if b["status"] == "pending"],
        "next_combinations": [_choice(schedule, sub)["combination_id"] for sub in schedule.active],
        "isolated": isolated, "blocked": [b["attempt_no"] for b in blocked] if recovery else [],
    })


def _continuation(db, schedule, launch, checkpoint):
    facts = _continuation_window(db, schedule, launch)
    if checkpoint is None:
        return {"continuation": facts}
    if any(b["status"] in ("completed", "pending") and b["proofs"] for b in facts["recent"]):
        basis = "incremental_evidence"
    else:
        require(facts["blocked"])
        basis = "isolated_model_recovery"
    require(checkpoint.get("review_kind") == basis and checkpoint.get("facts") == facts)
    run = schedule.run
    db.proof("research", run["research_id"], str(facts["after_attempt"]), "continuation_checkpoint",
             checkpoint, run["request_id"], metadata={"basis": basis})


def next_attempt(schedule):
    run = schedule.run
    positions = schedule.positions
    number = len(positions) + 1
    require(not positions or positions[-1]["attempt_no"] == number - 1)
    require(all(run[k] is None or number <= run[k] for k in ("campaign_batch_limit", "max_iterations")))
    if run["mode"] != "campaign":
        require(run["mode"] not in ("batch", "field_prestudy") or number == 1)
        require(all(b["settled_at"] is not None for b in positions))
    return number


def reserve_regular(db: Records, worker, bid, hold, checkpoint):
    run = authorized_run(db, worker, "batch", bid)
    rid = run["research_id"]
    require(bid and bid.strip() and run["mode"] in ("case", "batch", "campaign"))
    previous = db.one("research_batch", research_id=rid, batch_id=bid)
    if previous:
        return batch_view(db, previous)
    stop = research_boundary(db, run, worker["launch_id"], "reserve:" + bid)
    if stop is not None:
        return {"research_stop": stop}
    scope = _scope(db, run)
    require(scope and scope["provenance"].get("blocked") is not True)
    schedule = Schedule(db, run)
    number = next_attempt(schedule)
    sub = combination = visit = None
    if run["mode"] == "campaign":
        continuing = effective_continuation(db, schedule)
        extra = number - 1 - len(schedule.combinations)
        if continuing and schedule.active and extra >= 0 and extra % len(schedule.active) == 0:
            review = _continuation(db, schedule, worker["launch_id"], checkpoint)
            if review:
                return review
        per_dataset = db.doc(run["request_id"]).get("max_batches") is not None
        require(all((d["attempt_limit"] is not None) == per_dataset for d in schedule.datasets.values()))
        chosen = _next(schedule, number, per_dataset, continuing)
        require(chosen)
        sub, combination = chosen["subtask_id"], chosen["combination_id"]
        require(schedule.datasets[sub]["status"] != "completed")
        visit = len(schedule.visits[sub]) + 1
        require(hold or not any(b["status"] == "held" for b in schedule.visits[sub]))
    else:
        require(not hold)
    now = db.now()
    batch = db.insert("research_batch", batch_id=bid, research_id=rid, subtask_id=sub,
                      combination_id=combination, round_no=visit, attempt_no=number,
                      status="held" if hold else "reserved", revision=1,
                      created_at=now, updated_at=now, context_id=scope["evidence_id"])
    return batch_view(db, batch)


def schedule_cursor(db: Records, worker):
    run = authorized_run(db, worker, "batch")
    schedule = Schedule(db, run)
    number = len(schedule.positions) + 1
    if run["mode"] == "campaign":
        per_dataset = db.doc(run["request_id"]).get("max_batches") is not None
        more = _next(schedule, number, per_dataset, effective_continuation(db, schedule)) is not None
    else:
        more = number <= (run["campaign_batch_limit"] or run["max_iterations"] or 1)
    stop = None
    if run["parent_research_id"] is None:
        stop = research_boundary(db, run, worker["launch_id"], f"next:{number}")
    return {"more": more and stop is None, "number": number,
            "charged": charged_expressions(db, run["task_id"]), "research_stop": stop}
