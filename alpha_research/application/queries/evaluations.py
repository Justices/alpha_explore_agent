"""Read, order and page evaluation evidence across managed workspaces."""

from datetime import datetime, timezone
import math

from alpha_research.application.queries.research.records import record_summaries
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.qualification.pool import policy_hash


SORT_FIELDS = {
    "candidate": {"updated_at", "alpha_id", "workflow", "status", "ra_fail_count",
                  "sharpe", "fitness", "turnover", "drawdown", "prod", "self", "pairwise"},
    "preferred": {"updated_at", "alpha_id", "workflow", "status", "sharpe", "fitness",
                  "turnover", "weight"},
}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _sort_value(row, kind, sort):
    if sort == "updated_at":
        value = row.get("updated_at") or row.get("created_at")
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return stamp.replace(tzinfo=timezone.utc).timestamp() if stamp.tzinfo is None else stamp.timestamp()
        except (TypeError, ValueError, AttributeError, OSError, OverflowError):
            return None
    if sort in {"alpha_id", "workflow", "status"}:
        value = row.get(f"{kind}_status") or row.get("status") if sort == "status" else row.get(sort)
        return value.casefold() if isinstance(value, str) and value else None
    if sort == "ra_fail_count":
        value = row.get(sort)
    elif sort in {"prod", "self", "pairwise"}:
        correlations = row.get("correlations")
        value = correlations.get(sort) if isinstance(correlations, dict) else None
        if sort == "pairwise":
            values = [abs(v) for v in value.values() if _number(v)] if isinstance(value, dict) else []
            return max(values, default=None)
    else:
        metrics = row.get("metrics")
        value = metrics.get(sort) if isinstance(metrics, dict) else None
    return value if _number(value) else None


def evaluation_history(root, tasks, *, kind, page=1, page_size=20,
                       sort="updated_at", direction="desc"):
    if kind not in SORT_FIELDS or sort not in SORT_FIELDS[kind]:
        raise ValueError("审核列表或排序字段无效")
    if direction not in {"asc", "desc"}:
        raise ValueError("排序方向无效")
    if type(page) is not int or page < 1:
        raise ValueError("页码必须是正整数")
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError("每页条数必须在 1 到 100 之间")

    current_policy = policy_hash(DEFAULT_CONFIG)
    rows = record_summaries(root, current_policy, f"{kind}_evaluations", limit=None)
    bindings = [tasks.binding(task["task_id"]) for task in tasks.list()] if tasks is not None else []
    shared = [binding for binding in bindings if binding.layout == "shared"]
    for row in rows:
        owners = [binding.task_id for binding in shared if binding.includes_record(row)]
        if len(owners) == 1:
            row["task_id"] = owners[0]
    for binding in bindings:
        if binding.layout == "shared":
            continue
        rows.extend(
            {**row, "task_id": binding.task_id}
            for row in record_summaries(binding.root, current_policy, f"{kind}_evaluations", limit=None)
        )

    # Stable identities break ties; missing or invalid values stay last in
    # either direction. Sort before slicing, including history older than 200.
    rows.sort(key=lambda row: tuple(str(row.get(key) or "") for key in
                                  ("alpha_id", "candidate_id", "task_id", "path")))
    valued, missing = [], []
    for row in rows:
        value = _sort_value(row, kind, sort)
        if value is None:
            missing.append(row)
        else:
            valued.append((value, row))
    valued.sort(key=lambda item: item[0], reverse=direction == "desc")
    ordered = [row for _, row in valued] + missing
    total = len(ordered)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, total_pages)
    start = (page - 1) * page_size
    return {"kind": kind, "rows": ordered[start:start + page_size], "total": total,
            "page": page, "page_size": page_size, "total_pages": total_pages,
            "sort": sort, "direction": direction}
