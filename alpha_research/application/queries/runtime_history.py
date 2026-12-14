"""Paged execution evidence; no scheduling, Simulation or qualification."""
from alpha_research.application.queries.pagination import page_rows, validate_page, validate_search, matches_query
from alpha_research.application.queries.workspace_records import workspace_records
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.qualification.pool import policy_hash

KINDS = {"super_runs": "super_run", "optimization_sources": "optimization_source",
         "optimization_runs": "optimization_run", "candidate_branches": "candidate_branch"}


def runtime_history(root, tasks, *, page=1, page_size=20, q="", direction="desc", kind=""):
    validate_page(page, page_size)
    needle = validate_search(q, direction)
    if kind and kind not in KINDS:
        raise ValueError("执行证据类型无效")
    rows = []
    current = policy_hash(DEFAULT_CONFIG)
    for name, storage in KINDS.items():
        if kind and name != kind:
            continue
        records = workspace_records(root, tasks, current, storage, bind_contract=True)
        rows.extend({"kind": name, "record": row} for row in records if matches_query(
            {**row, "kind": name}, needle,
            ("kind", "id", "alpha_id", "run_id", "branch_id", "source_alpha_id",
             "candidate_alpha_id", "task_id", "status", "region", "workflow")))
    rows.sort(key=lambda item: (str(item["record"].get("updated_at") or item["record"].get("created_at") or ""),
                               item["kind"], str(item["record"].get("id") or ""),
                               str(item["record"].get("task_id") or ""), str(item["record"].get("path") or "")),
              reverse=direction == "desc")
    return page_rows(rows, page=page, page_size=page_size)
