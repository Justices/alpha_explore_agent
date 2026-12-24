"""Shared Alpha browser filters and independent manual-record projection.

Agent results are projected by the PostgreSQL alpha_browser query.
"""
import math

from alpha_research.application.queries.pagination import page_rows, validate_page, validate_search

FILTERS = {"q", "region", "workflow", "status", "qualification", "minSharpe", "minFitness",
           "maxTurnover", "maxDrawdown", "metric", "minMetric", "maxMetric"}
RULES = (("minSharpe", "sharpe", True), ("minFitness", "fitness", True),
         ("maxTurnover", "turnover", False), ("maxDrawdown", "drawdown", False))


def _numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def manual_items(records):
    cases = {row["id"]: row for row in records["cases"]}
    rows = []
    for alpha in records["alphas"]:
        case = cases[alpha["caseId"]]
        rows.append({"id": alpha["id"], "name": alpha.get("name") or alpha["id"],
                     "alphaId": alpha.get("alphaId"), "candidateId": None,
                     "region": case.get("region"), "workflow": case.get("workflow"),
                     "status": alpha.get("auditStatus") or alpha.get("status") or "手工录入",
                     "metrics": alpha.get("metrics") or {}, "alpha": alpha, "case": case})
    return rows


def _filter_options(rows):
    return {**{name: sorted({row[key] for row in rows if isinstance(row.get(key), str) and row[key].strip()})
               for name, key in (("regions", "region"), ("workflows", "workflow"), ("statuses", "status"))},
            "metrics": sorted({key for row in rows for key, value in row["metrics"].items() if _numeric(value)})}


def _parse_filters(filters):
    if set(filters) - FILTERS or any(not isinstance(v, str) or len(v) > 200 for v in filters.values()):
        raise ValueError("Alpha 筛选参数无效")
    if filters.get("qualification", "") not in {"", "candidate", "preferred"}:
        raise ValueError("资格索引类型无效")
    rules = list(RULES)
    if filters.get("metric"):
        rules.extend((("minMetric", filters["metric"], True), ("maxMetric", filters["metric"], False)))
    bounds = []
    for key, metric, minimum in rules:
        value = filters.get(key, "").strip()
        if value:
            try:
                limit = float(value)
            except ValueError as exc:
                raise ValueError("指标筛选必须是有限数值") from exc
            if not math.isfinite(limit):
                raise ValueError("指标筛选必须是有限数值")
            bounds.append((metric, minimum, limit))
    return filters, bounds


def alpha_filters(filters, ids):
    filters, bounds = _parse_filters(filters or {})
    if ids is not None and (not isinstance(ids, list) or not 1 <= len(ids) <= 4
                            or any(not isinstance(x, str) or not x or len(x) > 200 for x in ids) or len(set(ids)) != len(ids)):
        raise ValueError("对比最多四个明确 Alpha ID")
    return filters, bounds


def alpha_page(rows, *, page=1, page_size=20, direction="asc", filters=None, ids=None):
    validate_page(page, page_size)
    validate_search("", direction)
    filters, bounds = alpha_filters(filters, ids)
    needle = filters.get("q", "").strip().casefold()

    def matches(row):
        qualification = filters.get("qualification")
        if qualification:
            entry = row.get("entry") or {}
            if entry.get("candidate_status") != "CANDIDATE":
                return False
            if qualification == "preferred" and entry.get("preferred_status") != "PREFERRED":
                return False
        if ids is not None and row["id"] not in ids:
            return False
        if any(filters.get(key) and row.get(key) != filters[key] for key in ("region", "workflow", "status")):
            return False
        if needle and not any(needle in str(row.get(key) or "").casefold()
                              for key in ("id", "name", "alphaId", "candidateId")):
            return False
        for metric, minimum, limit in bounds:
            value = row["metrics"].get(metric)
            if not _numeric(value) or (value < limit if minimum else value > limit):
                return False
        return True

    selected = sorted((row for row in rows if matches(row)), key=lambda row: row["id"], reverse=direction == "desc")
    return {**page_rows(selected, page=page, page_size=page_size), "options": _filter_options(rows)}
