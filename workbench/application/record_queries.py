"""Read-only manual record browsing; the v1 CAS document remains the write owner."""
from collections import Counter

from alpha_research.application.queries.pagination import page_rows, validate_page, validate_search, matches_query
from alpha_research.state.fingerprint import fingerprint_json
from workbench.application.database_views import checked_page


def record_page(*, kind, page=1, page_size=20, q="", direction="asc", snapshot, page_version=None):
    validate_page(page, page_size)
    needle = validate_search(q, direction)
    if kind not in {"cases", "alphas"}:
        raise ValueError("手工记录列表类型无效")
    records, revision = snapshot
    cases = {row["id"]: row for row in records["cases"]}
    counts = Counter(row["caseId"] for row in records["alphas"])
    if kind == "cases":
        keys = ("id", "name", "workflow", "region", "phase", "dataset", "category",
                "delay", "universe", "ppa", "sourceId", "objective")
        rows = [{**{key: row.get(key) for key in keys}, "alpha_count": counts[row["id"]]}
                for row in records["cases"]]
        search_keys = ("id", "name", "workflow", "region", "dataset", "category", "phase")
    else:
        rows = [{"id": row["id"], "name": row["name"], "alphaId": row.get("alphaId"),
                 "caseId": row["caseId"], "case_name": cases[row["caseId"]]["name"],
                 "receipt_present": bool(row.get("receipt"))} for row in records["alphas"]]
        search_keys = ("id", "name", "alphaId", "caseId", "case_name")
    filtered = [row for row in rows if matches_query(row, needle, search_keys)]
    filtered.sort(key=lambda row: row["id"], reverse=direction == "desc")
    data = {**page_rows(filtered, page=page, page_size=page_size), "kind": kind,
            "page_version": fingerprint_json([kind, revision, page_size, needle, direction]),
            "revision": revision, "case_count": len(cases), "alpha_count": len(records["alphas"])}
    return checked_page(data, {"page_version": page_version})
