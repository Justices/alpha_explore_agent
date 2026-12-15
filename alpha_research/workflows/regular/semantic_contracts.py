"""Shared, deterministic validation contracts for semantic profiles and field plans."""

from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.semantic_evidence import (
    SEMANTIC_ROLES, _check_semantic_row, _text,
)

PROFILE_CONTRACT = "dataset_semantics_v2"
PACKET_SIZE = 8
STABLE_REQUEST_POLICY = "stable_definitions_v1"
PACKET_CACHE_CONTRACT = "semantic_exact_packet_v1"
DATASET_CACHE_CONTRACT = "semantic_exact_dataset_v1"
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

def _diagnostic_projection(inputs, ids=None):
    if "field_diagnostics" not in inputs:
        return {}
    return {"field_diagnostics": [row for row in inputs["field_diagnostics"]
                                  if ids is None or row["field_id"] in ids]}


def _dataset_request(inputs):
    return {
        **{key: inputs[key] for key in ("dataset_id", "scope", "dataset_description", "field_metadata_policy") if key in inputs},
        "fields": inputs["fields"], "attribute_keys": list(DATASET_ATTRIBUTES),
        **_diagnostic_projection(inputs),
    }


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
            if not _text(value["value"]) or not _text(excerpt) or not _text(source.get("description")) or excerpt not in source["description"]:
                raise ResearchError(f"semantic attribute {key} excerpt is not in the source")
        elif set(value) == {"value", "source_key"}:
            source_key = METADATA_KEYS.get(key)
            if (source_key is None or value["source_key"] != source_key
                    or source.get(source_key) is None or source[source_key] != value["value"]):
                raise ResearchError(f"semantic attribute {key} metadata is not source-bound")
        else:
            raise ResearchError(f"semantic attribute {key} evidence format is invalid")


def _dataset(row, inputs):
    _check_semantic_row(row, inputs["dataset_description"])
    _attributes(row, DATASET_ATTRIBUTES, {"description": inputs["dataset_description"]})


def _fields(rows, sources):
    if not isinstance(rows, list) or len(rows) != len(sources):
        raise ResearchError("semantic analysis must cover the exact field packet")
    for index, (row, source) in enumerate(zip(rows, sources), start=1):
        try:
            _check_semantic_row(row, source.get("description"))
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


def _ordered_fields(answer, sources):
    """Canonicalize order only after checking the exact set of identities."""
    rows = answer.get("fields") if isinstance(answer, dict) else None
    if not isinstance(rows, list) or len(rows) != len(sources):
        raise ResearchError("semantic analysis must cover the exact field packet")
    by_id = {}
    for row in rows:
        if not isinstance(row, dict) or not _text(row.get("field_id")):
            raise ResearchError("semantic field identity is missing")
        field = row["field_id"]
        if field in by_id:
            raise ResearchError("semantic field identity is duplicated")
        by_id[field] = row
    ids = [source["id"] for source in sources]
    if set(by_id) != set(ids):
        raise ResearchError("semantic field identities differ from the captured packet")
    ordered = [by_id[field] for field in ids]
    _fields(ordered, sources)
    return ordered
