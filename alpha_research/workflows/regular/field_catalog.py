"""Deterministic field-catalog admission and persisted Campaign field pools."""

from alpha_research.workflows.regular.errors import ResearchError


def _rows(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("results", "result", "operators"):
            if key in payload:
                return _rows(payload[key])
    raise ResearchError("catalog response is not a readable list")


def _field_summaries(fields):
    """Keep field discovery contexts focused while preserving the full saved catalog."""
    keys = ("id", "type", "description", "coverage", "dateCoverage",
            "userCount", "alphaCount", "fieldCount", "valueScore", "units",
            "updateFrequency", "publicationLag")
    return [{key: row[key] for key in keys if key in row}
            for row in fields if isinstance(row, dict)]


OPTIONAL_METADATA_POLICY = "optional_enrichment_v1"


def optional_field_metadata(context):
    return getattr(context, "field_metadata_policy", None) == OPTIONAL_METADATA_POLICY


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


def _catalog(rows, dataset_id, *, allow_missing_metadata=False):
    return {field_id: {"type": row["type"], "dataset": dataset_id}
            for field_id, row in _admissible_field_rows(rows, dataset_id,
                allow_missing_metadata=allow_missing_metadata).items()}


def _passes_field_prefilter(row, *, allow_missing_metadata=False):
    coverage, date_coverage = row.get("coverage"), row.get("dateCoverage")
    alpha_count = row.get("alphaCount")
    def coverage_ok(value):
        return (allow_missing_metadata and value is None) or (type(value) in (int, float) and 0.5 <= value <= 1)
    return (coverage_ok(coverage) and coverage_ok(date_coverage)
            and ((allow_missing_metadata and alpha_count is None)
                 or (type(alpha_count) is int and 0 <= alpha_count <= 800)))
