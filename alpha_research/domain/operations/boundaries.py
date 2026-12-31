"""Stop only at a settled research boundary, using the same goal decision as the UI."""

from alpha_research.domain.research_goal import evaluate_goal

from .batch_facts import Schedule, batch_attribution_outstanding, charged_expressions
from .common import Records, instant, require, wire
from .obligations import research_stop
from .reviews import task_goal_facts


def _unsettled(db, schedule):
    if any(b["settled_at"] is None for b in schedule.positions):
        return True
    return schedule.run["workflow"] == "regular" and batch_attribution_outstanding(
        db, [b["batch_id"] for b in schedule.positions])


def _remaining_work(db, schedule, reason):
    root = schedule.run
    rid = root["research_id"]
    limit = root["max_iterations"] or root["campaign_batch_limit"]
    attempted = {b["combination_id"] for b in schedule.positions if b["status"] == "completed"}
    combinations = [
        {"dataset_id": c["dataset_id"], "combination_id": cid, "category": c["category_id"],
         "region": c["region"], "delay": c["delay"], "universe": c["universe"]}
        for cid, c in schedule.combinations.items() if cid not in attempted
    ]
    visits, branches = [], []
    if schedule.datasets:
        started = {r["parent_subtask_id"] for r in db.rows("research_run", parent_research_id=rid)}
        selections = db.rows("research_evidence", project_id=db.project_id, owner_kind="subtask",
                             owner_id=list(schedule.datasets), kind="dataset_selection", usage_key="selection")
        accepted = {s["owner_id"]: s["evidence_id"] for s in selections
                    if db.doc(s["evidence_id"]).get("branch") == "authorized"}
        for sub, dataset in schedule.datasets.items():
            count = schedule.expected(sub) - len(schedule.visits[sub])
            if count > 0:
                visits.append({"dataset_id": dataset["dataset_id"], "remaining": count})
            if sub in accepted and sub not in started:
                branches.append({"dataset_id": dataset["dataset_id"], "authorization_id": accepted[sub],
                                 "reason_code": reason})
    return {
        "unexamined": combinations, "unstarted_branches": branches,
        "remaining_iterations": limit - len(schedule.positions) if limit is not None else None,
        "remaining_visits": visits, "continuous": schedule.continuous,
    }


def research_boundary(db: Records, run, launch, decision_point):
    tid = run["task_id"]
    prior = research_stop(db, tid)
    if prior is not None:
        return prior
    root = db.require("research_run", project_id=db.project_id, task_id=tid, parent_research_id=None)
    task = db.require("research_task", project_id=db.project_id, task_id=tid, stop_requested_at=None,
                      request_id=root["request_id"])
    goal = db.doc(root["request_id"]).get("goal_criteria")
    cap = task["expression_limit"]
    if goal is None and cap is None:
        return None
    schedule = Schedule(db, root)
    if _unsettled(db, schedule):
        return None
    facts = wire(task_goal_facts(db, tid)) if goal else None
    progress = evaluate_goal(goal, facts)
    require(progress["reason_code"] != "GOAL_SNAPSHOT_UNAVAILABLE")
    refs = sorted(progress["evidence_refs"], key=lambda ref: ref["alpha_id"])
    used = charged_expressions(db, tid)
    if progress["status"] == "met":
        reason = "GOAL_REACHED"
    elif cap is not None and used >= cap:
        reason = "EXPRESSION_LIMIT_REACHED"
    else:
        return None
    document = {
        "task_id": tid, "research_id": root["research_id"], "launch_id": launch,
        "request_id": root["request_id"], "revision": str(task["revision"]),
        "position": decision_point, "reason_code": reason, "as_of": progress["as_of"] or db.now(),
        "goal_criteria": goal, "evidence_refs": refs, "matched_count": len(refs),
        "charged": used, "expression_limit": cap,
        "remaining_expressions": cap - used if cap is not None else None,
        **_remaining_work(db, schedule, reason),
    }
    now = db.now()
    require(all(instant(ref["valid_until"]) > now for ref in refs), "P0409")
    stop_id = db.proof("research", root["research_id"], "research-stop", "research_stop",
                       document, root["request_id"])
    return dict(document, stop_id=stop_id)
