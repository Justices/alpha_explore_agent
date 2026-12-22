from datetime import datetime, timezone

import math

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
