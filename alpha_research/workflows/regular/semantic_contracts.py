"""Shared, deterministic validation contracts for semantic profiles and field plans."""

from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.semantic_evidence import (
    SEMANTIC_ROLES, check_semantic_row, semantic_text,
)

_DYNAMIC_STATISTICS = frozenset(("coverage", "dateCoverage", "userCount", "alphaCount", "valueScore"))
DATASET_ATTRIBUTES = (
    "data_source", "economic_activity", "generation_mechanism", "information_channel",
    "indicator_system", "research_boundary",
)
FIELD_ATTRIBUTES = (
    "economic_object", "measurement_type", "temporal_type", "forecast_horizon",
    "statistical_type", "unit", "information_event", "update_frequency", "publication_lag",
)
METADATA_KEYS = {"unit": "units", "update_frequency": "updateFrequency",
                 "publication_lag": "publicationLag"}
USES = ("signal", "auxiliary", "metadata", "unknown")

def diagnostic_projection(inputs, ids=None):
    if "field_diagnostics" not in inputs:
        return {}
    return {"field_diagnostics": [row for row in inputs["field_diagnostics"]
                                  if ids is None or row["field_id"] in ids]}


def stable_semantic_inputs(inputs):
    """Statistics affect field admission, not the captured economic definitions."""
    return {**inputs, "fields": [
        {key: value for key, value in row.items() if key not in _DYNAMIC_STATISTICS}
        for row in inputs["fields"]
    ]}


def _attributes(row, keys, source):
    attrs = row.get("attributes")
    if not isinstance(attrs, dict) or set(attrs) != set(keys):
        raise ResearchError("semantic attributes are incomplete")
    for key, value in attrs.items():
        if value is None:
            continue
        if not isinstance(value, dict) or "value" not in value:
            raise ResearchError(f"semantic attribute {key} lacks source evidence")
        if set(value) == {"value", "source_excerpt"}:
            excerpt = value["source_excerpt"]
            if not semantic_text(value["value"]) or not semantic_text(excerpt) or not semantic_text(source.get("description")) or excerpt not in source["description"]:
                raise ResearchError(f"semantic attribute {key} excerpt is not in the source")
        elif set(value) == {"value", "source_key"}:
            source_key = METADATA_KEYS.get(key)
            if (source_key is None or value["source_key"] != source_key
                    or source.get(source_key) is None or source[source_key] != value["value"]):
                raise ResearchError(f"semantic attribute {key} metadata is not source-bound")
        else:
            raise ResearchError(f"semantic attribute {key} evidence format is invalid")


def validated_semantic_fields(rows, sources):
    if not isinstance(rows, list) or len(rows) != len(sources):
        raise ResearchError("semantic analysis must cover the exact field packet")
    for index, (row, source) in enumerate(zip(rows, sources), start=1):
        try:
            check_semantic_row(row, source.get("description"))
            if row.get("field_id") != source["id"]:
                raise ResearchError("semantic field identity is invalid")
            if row.get("semantic_role") not in tuple(SEMANTIC_ROLES):
                raise ResearchError("semantic_role is invalid")
            if row.get("signal_use") not in USES:
                raise ResearchError("signal_use is invalid")
            _attributes(row, FIELD_ATTRIBUTES, source)
        except ResearchError as exc:
            # All messages above are application-authored, not model text.
            raise ResearchError(f"field row {index}: {exc}") from exc
