"""Research visibility, frozen case scope and task state within a single fact snapshot."""

from collections import Counter
from operator import itemgetter

from .common import Facts, require


_LINK = ("research_id", "parent_research_id", "project_id", "task_id")
_CASE_KEY = ("research_id", "subtask_id", "combination_id")
_SCOPE = ("dataset_id", "instrument_type", "region", "delay", "universe")


def visible_runs(db: Facts, *, columns=None, **filters):
    """Only a live task with an intact, visible ancestry can contribute results."""
    fields = tuple(dict.fromkeys((*_LINK, *columns))) if columns else None
    rows = db.runs.find(columns=fields, deleted_at=None, **filters)
    if not rows:
        return []
    nodes = {r["research_id"]: r for r in rows}
    pending = rows
    seen = set(nodes)
    while missing := {r["parent_research_id"] for r in pending if r["parent_research_id"]} - seen:
        seen.update(missing)
        pending = db.runs.find(research_id=missing, deleted_at=None, columns=_LINK)
        nodes.update((r["research_id"], r) for r in pending)
    active = {(t["project_id"], t["task_id"]) for t in db.tasks.find(task_id={r["task_id"] for r in nodes.values()}, deleted_at=None,
        columns=("project_id", "task_id"))}

    def visible(row):
        visited = set()
        project = row["project_id"]
        while row is not None:
            rid = row["research_id"]
            if (rid in visited or project != row["project_id"] or (project, row["task_id"]) not in active):
                return False
            if row["parent_research_id"] is None:
                return True
            visited.add(rid)
            row = nodes.get(row["parent_research_id"])
        return False

    return [{k: r[k] for k in columns} if columns else r for r in rows if visible(r)]


def visible_run(db: Facts, **filters):
    rows = visible_runs(db, **filters)
    require(len(rows) <= 1)
    return rows[0] if rows else None


def case_scopes(db: Facts, research_id, *, case_id=None):
    """Resolve campaign cases against their own combination and preserve standalone cases."""
    filters = {"case_id": case_id} if case_id is not None else {}
    cases = db.cases.find(research_id=research_id, columns=("case_id", *_CASE_KEY, *_SCOPE), **filters)
    keys = {c["combination_id"] for c in cases if c["combination_id"] is not None}
    combinations = {}
    if keys:
        combinations = {itemgetter(*_CASE_KEY)(c): c for c in db.combinations.find(research_id=research_id, combination_id=keys, columns=(*_CASE_KEY, *_SCOPE))}
    for case in cases:
        if case["combination_id"] is not None:
            match = combinations.get(itemgetter(*_CASE_KEY)(case))
            require(match is not None, "RECORD_NOT_FOUND")
            case.update({k: match[k] for k in _SCOPE})
    return {c["case_id"]: c for c in cases}


def pending_groups(db: Facts, task_ids=None):
    """An unsettled attempt still occupies its task's account, even after a task is hidden."""
    filters = {"task_id": task_ids} if task_ids is not None else {}
    return Counter(r["task_id"] for r in db.attempts.find(settled_at=None, columns=("task_id",), **filters))


def latest_launch(history):
    return max(history, key=itemgetter("generation"), default=None)
