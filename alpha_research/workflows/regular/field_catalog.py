"""Deterministic field-catalog admission and persisted Campaign field pools."""

from alpha_research.workflows.regular.errors import ResearchError


def _admissible_field_rows(rows, dataset_id, *, allow_missing_metadata=False, allow_empty=False):
    eligible = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            continue
        ds = row.get("dataset") or {}
        ds_id = ds.get("id") if isinstance(ds, dict) else ds
        if (ds_id != dataset_id or row.get("type") not in {"MATRIX", "VECTOR"}
                or (not allow_missing_metadata and (not isinstance(row.get("description"), str)
                    or not row["description"].strip()))):
            continue
        eligible[row["id"]] = row
    if not eligible and not allow_empty:
        raise ResearchError("selected Dataset has no readable fields")
    return eligible


def _passes_field_prefilter(row, *, allow_missing_metadata=False):
    coverage, date_coverage = row.get("coverage"), row.get("dateCoverage")
    alpha_count = row.get("alphaCount")
    def coverage_ok(value):
        return (allow_missing_metadata and value is None) or (type(value) in (int, float) and 0.5 <= value <= 1)
    return (coverage_ok(coverage) and coverage_ok(date_coverage)
            and ((allow_missing_metadata and alpha_count is None)
                 or (type(alpha_count) is int and 0 <= alpha_count <= 800)))


def eligible_fields(fields, dataset_id):
    rows = _admissible_field_rows(fields, dataset_id, allow_missing_metadata=True, allow_empty=True)
    return [name for name, row in rows.items() if _passes_field_prefilter(row, allow_missing_metadata=True)]
