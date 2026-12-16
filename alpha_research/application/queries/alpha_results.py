"""Read-only Alpha inventory and exact-evidence projection.

Pool verdicts remain owned by CandidatePool. Filtering is for browsing only,
and cannot change Candidate or Preferred eligibility. Full history is used to
detect ambiguous evidence before pagination.
"""
import math
import re
from collections import defaultdict

from alpha_research.application.queries.pagination import page_rows, validate_page, validate_search
from alpha_research.application.queries.evaluations import evaluation_rows_many
from alpha_research.application.queries.workspace_records import workspace_bindings
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.qualification.pool import CandidatePool, policy_hash
from alpha_research.state.records import ResearchRecordStore

DIGEST = re.compile(r"[0-9a-f]{64}\Z")
FILTERS = {"q", "region", "workflow", "status", "qualification", "minSharpe", "minFitness",
           "maxTurnover", "maxDrawdown", "metric", "minMetric", "maxMetric"}
RULES = (("minSharpe", "sharpe", True), ("minFitness", "fitness", True),
         ("maxTurnover", "turnover", False), ("maxDrawdown", "drawdown", False))


def merge_pool_entries(pool):
    """Retain the latest assessment across roots, never the latest passing one."""
    grouped = defaultdict(list)
    for item in pool.get("entries", []):
        grouped[item["alpha_id"]].append(item)
    entries = [max(rows, key=lambda row: (row["latest_updated_at"], row["candidate_id"]))
               for rows in grouped.values()]
    return {**pool, "entries": entries, "alpha_count": len(entries),
            "candidate_count": sum(row["candidate_status"] == "CANDIDATE" for row in entries),
            "preferred_count": sum(row["candidate_status"] == "CANDIDATE" and
                                   row["preferred_status"] == "PREFERRED" for row in entries)}


def workspace_pool(root, tasks, *, bindings=None):
    current_policy = policy_hash(DEFAULT_CONFIG)
    pool = {"status": "available", "entries": [], "schema_version": 1}
    bindings = workspace_bindings(tasks) if bindings is None else bindings
    sources = [(root, None)] + [(binding.root, binding.task_id) for binding in bindings
                                if binding.layout != "shared"]
    for folder, task_id in sources:
        try:
            local = CandidatePool(ResearchRecordStore(folder)).build_index(current_policy_sha256=current_policy)
            pool["entries"].extend({**row, **({"task_id": task_id} if task_id else {})}
                                   for row in local["entries"])
        except (OSError, ValueError, TypeError, KeyError):
            pool["status"] = "unavailable"
    return merge_pool_entries(pool)


def _identity(row, *, pool=False):
    values = (row.get("alpha_id"), row.get("candidate_id"),
              row.get("latest_policy_sha256" if pool else "policy_sha256"),
              row.get("latest_evidence_sha256" if pool else "evidence_sha256"))
    if (not all(isinstance(value, str) and value for value in values)
            or not all(DIGEST.fullmatch(value) for value in values[2:])):
        return None
    return values


def _evidence_index(rows):
    index = defaultdict(list)
    for row in rows:
        if row.get("evidence_origin") == "OFFLINE_DOMAIN_MOCK":
            continue
        identity = _identity(row)
        if identity:
            index[identity].append(row)
    return index


def _unique(index, identity):
    matches = index.get(identity, [])
    return matches[0] if len(matches) == 1 else None


def _numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def _metrics(evidence):
    if evidence is None:
        return {}
    correlations = evidence.get("correlations") or {}
    metrics = evidence.get("metrics") or {}
    if not isinstance(correlations, dict) or not isinstance(metrics, dict):
        return {}
    pairwise = correlations.get("pairwise")
    pair = [abs(value) for value in pairwise.values() if _numeric(value)] if isinstance(pairwise, dict) else []
    return {**metrics, "prod": correlations.get("prod"), "self": correlations.get("self"),
            "pairwise": max(pair, default=None)}


def agent_items(pool, candidates, preferred):
    if pool.get("status") != "available":
        return []
    evidence, selection = _evidence_index(candidates), _evidence_index(preferred)
    rows = []
    for entry in pool.get("entries", []):
        if not all(isinstance(entry.get(key), str) and entry[key] for key in ("alpha_id", "candidate_id")):
            continue
        identity = _identity(entry, pool=True)
        candidate = _unique(evidence, identity)
        pref = _unique(selection, identity)
        source = next((row for row in entry.get("sources", [])
                       if row.get("candidate_id") == entry["candidate_id"]), {})
        rows.append({"id": entry["alpha_id"], "name": entry["alpha_id"], "alphaId": entry["alpha_id"],
                     "candidateId": entry["candidate_id"], "region": (candidate or {}).get("region") or source.get("region"),
                     "workflow": (candidate or {}).get("workflow") or source.get("workflow"),
                     "status": entry.get("candidate_status"), "metrics": _metrics(candidate),
                     "entry": entry, "candidate_evidence": candidate, "preferred_evidence": pref})
    return rows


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


def alpha_page(rows, *, page=1, page_size=20, direction="asc", filters=None, ids=None):
    validate_page(page, page_size)
    validate_search("", direction)
    filters, bounds = _parse_filters(filters or {})
    if ids is not None and (not isinstance(ids, list) or not 1 <= len(ids) <= 4
                            or any(not isinstance(x, str) or not x or len(x) > 200 for x in ids) or len(set(ids)) != len(ids)):
        raise ValueError("对比最多四个明确 Alpha ID")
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


def agent_page(root, tasks, *, bindings=None, **query):
    bindings = workspace_bindings(tasks) if bindings is None else bindings
    pool = workspace_pool(root, tasks, bindings=bindings)
    # Fail closed across any unreadable workspace. Counts remain unavailable,
    # and duplicate evidence in any workspace is detected before slicing.
    if pool["status"] == "available":
        evidence = evaluation_rows_many(root, tasks, ("candidate", "preferred"), bindings=bindings)
        rows = agent_items(pool, evidence["candidate"], evidence["preferred"])
    else:
        rows = []
    return {**alpha_page(rows, **query),
            "pool": {key: pool.get(key) if pool["status"] == "available" or key == "status" else None
                     for key in ("status", "alpha_count", "candidate_count", "preferred_count")}}
