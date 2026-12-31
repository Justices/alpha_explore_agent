"""Task list projections and page-local simulation progress."""

from collections import Counter, defaultdict

from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION

from .access import execution_scope_permitted
from .batch_facts import charged_by_task
from .common import Facts
from .obligations import task_ids_with_unsettled_external
from .tasks import queue_eligible
from .workbench_actions import can_delete
from .workbench_campaigns import campaign_rows, latest_reviews

TASK_AREAS = ("tasks", "campaigns", "runtime")


def latest_attempts(db, unit_ids):
    latest = {}
    attempts = db.rows("submission_attempt", unit_id=unit_ids,
                       columns=("attempt_id", "unit_id", "attempt_no", "status", "location_path", "settled_at"))
    for attempt in attempts:
        uid = attempt["unit_id"]
        if uid not in latest or attempt["attempt_no"] > latest[uid]["attempt_no"]:
            latest[uid] = attempt
    return latest


def _count(counter, unit, attempt, reviewed):
    count, state = unit["member_count"], unit["status"]
    waiting = state in ("PUBLISHED", "PREPARED") or attempt == "PROVEN_UNSENT"
    skipped = state in ("BUDGET_EXHAUSTED", "BUDGET_SKIPPED")
    stopped = state in ("CANCELLED_UNSENT", "STOPPED_BEFORE_SUBMISSION") or attempt == "TERMINAL_FAILURE"
    finished = state == "READ_BACK"
    submitted = not finished and (attempt in ("SUBMITTED", "COMPLETE") or state == "RESPONSE_RECEIVED")
    counter["published_groups"] += 1
    counter["published_expressions"] += count
    counter["waiting"] += waiting
    counter["waiting_expressions"] += count if waiting else 0
    counter["submitted"] += submitted
    counter["read_back"] += finished
    counter["qualification_pending"] += finished and unit["kind"] == "regular" and count != reviewed
    counter["unresolved"] += not (finished or waiting or skipped or stopped or submitted)
    counter["stopped"] += stopped
    counter["budget_skipped"] += skipped


def task_progress(db: Facts, modes):
    """Count each intent once even if it has multiple attempts, results or reviews."""
    if not modes:
        return {}
    tasks = {r["research_id"]: r["task_id"] for r in db.rows(
        "visible_run", project_id=db.project_id, task_id=list(modes), columns=("research_id", "task_id"))}
    units = db.rows("simulation_intent", research_id=list(tasks),
                    columns=("research_id", "unit_id", "kind", "status", "member_count"))
    attempts = latest_attempts(db, [u["unit_id"] for u in units])
    regular = [u["unit_id"] for u in units if u["kind"] == "regular" and u["status"] == "READ_BACK"]
    results = db.rows("alpha_result", project_id=db.project_id, unit_id=regular, columns=("result_id", "unit_id"))
    reviews = latest_reviews(db, results)
    reviewed = Counter(x["unit_id"] for x in results if x["result_id"] in reviews
                       and reviews[x["result_id"]]["candidate_status"] != "EVALUATION_PENDING")
    families = defaultdict(Counter)
    for unit in units:
        tid, uid = tasks[unit["research_id"]], unit["unit_id"]
        kind = unit["kind"]
        if kind in ("super", "optimization"):
            family = kind
        elif kind == ("diagnostic" if modes[tid] == "field_prestudy" else "regular"):
            family = "queue"
        else:
            continue
        _count(families[tid, family], unit, attempts.get(uid, {}).get("status"), reviewed[uid])
    progress = {}
    for tid in modes:
        queue = families[tid, "queue"]
        native = {}
        for family in ("super", "optimization"):
            if (tid, family) in families:
                counts = families[tid, family]
                native[family] = dict(prepared=counts["waiting"], submitted=counts["submitted"],
                                      read_back=counts["read_back"], stopped=counts["stopped"] + counts["budget_skipped"],
                                      unresolved=counts["unresolved"])
        progress[tid] = dict(native_simulations=native, expression_queue={k: queue[k] for k in (
            "published_groups", "published_expressions", "waiting", "waiting_expressions", "submitted", "read_back",
            "qualification_pending", "unresolved", "stopped", "budget_skipped")})
    return progress


def workbench_task_facts(db: Facts, task, run, launch, history):
    allowed = []
    if (launch["status"] in ("exited", "isolated") and task["status"] != "completed" and run["status"] != "completed"
            and not run["parent_research_id"] and task["contract_version"] == RESEARCH_CONTRACT_VERSION
            and any(l["command_kind"] == "start" and (l["session_status"] not in (None, "prepared")
                    or task["mode"] == "profile" and l["started_at"]) for l in history)):
        for command in ("resume", "continue", "attribution"):
            option = dict(launch, command_kind=command, target_ref=None, research_id=run["research_id"])
            if execution_scope_permitted(db, option, run, "bind"):
                allowed.append(command)
    return dict(queue_eligible=queue_eligible(db, task, launch) if launch["status"] == "queued" else None,
                reserved_slots=launch["reserved_slots"] if not launch["closed_at"] else None, allowed_commands=allowed)


def _included(run, area, kind):
    if area == "tasks" and run["parent_research_id"] is not None:
        return False
    if area == "campaigns" and not run["campaign_id"]:
        return False
    if area == "runtime" and run["workflow"] not in ("super", "optimization"):
        return False
    category = {"field_prestudy": "prestudy", "profile": "cognition"}.get(run["mode"], "alpha")
    task_kind = {"prestudy": "prestudy", "cognition": "profile", "alpha": "research"}[category]
    return kind in (None, "all", task_kind, run["workflow"], run["mode"], category)


def _totals(db, runs):
    ids = [r["research_id"] for r in runs]
    totals = {rid: dict(has_summary=False, subtasks_count=0, batches_attempted=0, batches_completed=0,
                        coverage=dict(eligible_combinations=0, completed_combinations=0)) for rid in ids}
    subtasks = {}
    for sub in db.rows("dataset_subtask", research_id=ids, columns=("research_id", "subtask_id")):
        subtasks[sub["subtask_id"]] = sub["research_id"]
        totals[sub["research_id"]]["subtasks_count"] += 1
    if subtasks:
        summaries = db.rows("research_evidence", project_id=db.project_id, owner_kind="subtask", owner_id=list(subtasks),
                            kind="dataset_selection", columns=("owner_id",))
        for proof in summaries:
            totals[subtasks[proof["owner_id"]]]["has_summary"] = True
    completed = set()
    for b in db.rows("research_batch", research_id=ids, columns=("research_id", "status", "combination_id")):
        data = totals[b["research_id"]]
        data["batches_attempted"] += 1
        if b["status"] == "completed":
            data["batches_completed"] += 1
            completed.add((b["research_id"], b["combination_id"]))
    for c in db.rows("research_combination", research_id=ids, columns=("research_id", "combination_id")):
        coverage = totals[c["research_id"]]["coverage"]
        coverage["eligible_combinations"] += 1
        coverage["completed_combinations"] += (c["research_id"], c["combination_id"]) in completed
    return totals


def task_rows(db: Facts, area, tid, opts, *, report=False):
    if opts.get("owner") == "unassigned":
        return
    visible = db.rows("visible_run", project_id=db.project_id, **({"task_id": tid} if tid is not None else {}))
    runs = [r for r in visible if _included(r, area, opts.get("kind"))]
    if not runs:
        return
    tids = list({r["task_id"] for r in runs})
    tasks = {t["task_id"]: t for t in db.rows("research_task", project_id=db.project_id, task_id=tids, deleted_at=None)}
    launches = defaultdict(list)
    for launch in db.rows("task_execution", task_id=tids):
        launches[launch["task_id"]].append(launch)
    pending = {p["task_id"]: p["pending_groups"] for p in db.rows("pending_capacity", task_id=tids)}
    unsettled = task_ids_with_unsettled_external(db, tids)
    totals = {} if report else _totals(db, runs)
    charged = {} if report else charged_by_task(db, tids)
    db.prefetch(r["request_id"] for r in runs)
    for run in runs:
        task_id, rid = run["task_id"], run["research_id"]
        task, history = tasks[task_id], launches[task_id]
        if not history:
            continue
        launch = max(history, key=lambda l: l["generation"])
        doc = workbench_task_facts(db, task, run, launch, history)
        doc.update(
            id=task_id, task_id=task_id, generation=launch["generation"], session_status=launch["session_status"],
            label=task["task_name"] or task["workflow"], task_name=task["task_name"], status=task["status"],
            launch_id=launch["launch_id"], launch_status=launch["status"], revision=task["revision"],
            task_kind=task["kind"], contract_version=task["contract_version"], stop_requested_at=task["stop_requested_at"],
            operation_id=task["operation_id"], slots=task["slots"], workflow=run["workflow"], mode=run["mode"],
            research_id=rid, created_at=task["created_at"], updated_at=task["updated_at"] if area == "tasks" else run["updated_at"],
            campaign_id=run["campaign_id"], source_alpha_id=run["source_alpha_id"], region=run["request_region"],
            reason=task["stop_reason"], objective=run["objective"], pending_groups=pending.get(task_id, 0),
            request=db.doc(run["request_id"]) if not report or task["kind"] == "research" else None,
            can_delete=can_delete(task, launch, task_id in unsettled))
        if not report:
            outstanding = sum(1 for _ in campaign_rows(db, run, "unresolved")) if area == "campaigns" else 0
            doc.update(**totals[rid], parent_research_id=run["parent_research_id"], run_status=run["status"],
                       budget=dict(used=dict(simulations=charged[task_id]), limits=dict(simulations=task["expression_limit"])),
                       unresolved_count=outstanding)
        yield rid, doc
