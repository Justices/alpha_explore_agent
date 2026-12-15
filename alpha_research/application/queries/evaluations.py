"""Read, order and page evaluation evidence across managed workspaces."""

from datetime import datetime, timezone
import math

from alpha_research.application.queries.workspace_records import workspace_records_many
from alpha_research.application.queries.pagination import page_rows, validate_page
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


def evaluation_rows_many(root, tasks, kinds, *, bindings=None):
    """Read several complete evaluation histories with one workspace binding snapshot."""
    kinds = tuple(dict.fromkeys(kinds))
    if not kinds or any(kind not in SORT_FIELDS for kind in kinds):
        raise ValueError("审核列表类型无效")
    storage = {kind: f"{kind}_evaluations" for kind in kinds}
    rows = workspace_records_many(root, tasks, policy_hash(DEFAULT_CONFIG),
                                   tuple(storage.values()), bindings=bindings)
    return {kind: rows[storage[kind]] for kind in kinds}


def evaluation_rows(root, tasks, kind, *, bindings=None):
    """Unbounded evidence input, not an HTTP response; shared roots counted once."""
    return evaluation_rows_many(root, tasks, (kind,), bindings=bindings)[kind]


def evaluation_history(root, tasks, *, kind, page=1, page_size=20,
                       sort="updated_at", direction="desc", bindings=None):
    if kind not in SORT_FIELDS or sort not in SORT_FIELDS[kind]:
        raise ValueError("审核列表或排序字段无效")
    if direction not in {"asc", "desc"}:
        raise ValueError("排序方向无效")
    validate_page(page, page_size)

    rows = evaluation_rows(root, tasks, kind, bindings=bindings)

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
    result = page_rows(ordered, page=page, page_size=page_size)
    return {"kind": kind, "rows": result.pop("items"), **result,
            "sort": sort, "direction": direction}
