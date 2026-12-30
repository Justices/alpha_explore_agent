"""Optional formal-research goals. Never infer thresholds from the objective."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from math import isfinite

from alpha_research.qualification.contracts import UNRESOLVED_STATUSES


def validate_goal(value, *, optimize_selected=False):
    if (not isinstance(value, dict)
            or set(value) - {"qualification", "count", "margin_gt_bp", "include_optimizations"}
            or value.get("qualification") not in ("CANDIDATE", "PREFERRED")
            or type(value.get("count")) is not int or value["count"] <= 0):
        raise ValueError("达标条件需要 CANDIDATE 或 PREFERRED 和正整数数量")
    margin = value.get("margin_gt_bp", 0)
    if type(margin) not in (int, float) or isinstance(margin, float) and not isfinite(margin):
        raise ValueError("Margin 门槛必须是有限数值，单位为 bp")
    include = value.get("include_optimizations", False)
    if type(include) is not bool or (include and not optimize_selected):
        raise ValueError("只有已授权优化选中来源的 Campaign 可计入子研究")
    return dict(value)


def _match(goal, row, as_of):
    ref = row.get("ref") or {}
    if not all(ref.get(k) for k in ("alpha_id", "result_id", "research_id", "readback_id", "review_id",
                                    "evidence_sha", "valid_until")):
        return None
    try:
        if datetime.fromisoformat(ref["valid_until"]) <= datetime.fromisoformat(as_of):
            return None
    except (ValueError, TypeError):
        return None
    candidate, preferred = row.get("candidate_status"), row.get("preferred_status")
    if not candidate or candidate in UNRESOLVED_STATUSES:
        return None
    if candidate != "CANDIDATE":
        return False
    if goal["qualification"] == "PREFERRED":
        if not preferred or preferred in UNRESOLVED_STATUSES:
            return None
        if preferred != "PREFERRED":
            return False
    if "margin_gt_bp" in goal:
        try:
            raw = Decimal(str(row.get("margin")))
        except InvalidOperation:
            return None
        if not raw.is_finite():
            return None
        # Move the exponent without rounding even for a long numeric readback.
        sign, digits, exponent = raw.as_tuple()
        return Decimal((sign, digits, exponent + 4)) > Decimal(str(goal["margin_gt_bp"]))
    return True


def evaluate_goal(criteria, facts):
    """Use the latest row per Alpha, newest first. None means the snapshot could not be read."""
    progress = {"target_count": criteria["count"] if criteria else None, "matched_count": None,
                "as_of": (facts or {}).get("as_of"), "evidence_refs": []}
    if criteria is None:
        return dict(progress, status="not_configured", reason_code="NO_GOAL")
    if not facts or not facts.get("as_of") or not isinstance(facts.get("rows"), list):
        return dict(progress, status="pending", reason_code="GOAL_SNAPSHOT_UNAVAILABLE")
    seen, pending = set(), False
    for row in facts["rows"]:
        alpha = row["alpha_id"]
        if alpha in seen:
            continue
        seen.add(alpha)
        if (row.get("child") and not criteria.get("include_optimizations")) or row.get("excluded"):
            continue
        matched = _match(criteria, row, facts["as_of"])
        if matched is None:
            pending = True
        elif matched and row["ref"]["alpha_id"] == alpha:
            progress["evidence_refs"].append(row["ref"])
    progress["matched_count"] = len(progress["evidence_refs"])
    if progress["matched_count"] >= criteria["count"]:
        return dict(progress, status="met", reason_code="GOAL_REACHED")
    if pending:
        return dict(progress, status="pending", reason_code="GOAL_EVIDENCE_PENDING")
    return dict(progress, status="not_met", reason_code="GOAL_NOT_MET")
