"""Bounded, recoverable economic semantics before hypothesis selection."""
import copy

from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.workflows.regular.errors import (
    ResearchError, BatchRecoveryRequired, SemanticDecisionRejected,
)
from alpha_research.observability import get_logger
from alpha_research.workflows.regular.field_catalog import _field_summaries
from alpha_research.workflows.regular.semantic_evidence import (
    SEMANTIC_ROLES, require_source_descriptions, _check_semantic_row, _text,
)

logger = get_logger(__name__)


PROFILE_CONTRACT = "dataset_semantics_v2"
PACKET_SIZE = 8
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


def semantic_inputs(context):
    description = context.dataset_selection.get("description")
    require_source_descriptions(description, context.fields)
    return {"contract": PROFILE_CONTRACT, "dataset_id": context.dataset_id,
            "scope": context.scope, "dataset_description": description,
            "fields": _field_summaries(context.fields)}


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
            if not _text(value["value"]) or not _text(excerpt) or excerpt not in source["description"]:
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
            _check_semantic_row(row, source["description"])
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


def validate_record(record, inputs, *, complete=False):
    if (not isinstance(record, dict) or record.get("contract") != PROFILE_CONTRACT
            or record.get("source_sha256") != fingerprint_json(inputs)
            or not _text(record.get("origin_research_id"))
            or type(record.get("complete")) is not bool):
        raise ResearchError("semantic checkpoint does not match captured sources")
    profile = record.get("profile")
    calls = record.get("analysis_calls")
    if not isinstance(profile, dict) or not isinstance(calls, list):
        raise ResearchError("semantic checkpoint is unreadable")
    rows, dataset = profile.get("fields"), profile.get("dataset")
    if not isinstance(rows, list) or len(rows) > len(inputs["fields"]):
        raise ResearchError("semantic field coverage is invalid")
    if dataset is None:
        if rows or calls or record["complete"]:
            raise ResearchError("semantic analysis lacks its Dataset stage")
    else:
        _dataset(dataset, inputs)
        _fields(rows, inputs["fields"][:len(rows)])
        expected = [("analyze_dataset_semantics", [])]
        for offset in range(0, len(rows), PACKET_SIZE):
            expected.append(("analyze_field_semantics",
                             [item["id"] for item in inputs["fields"][offset:offset + PACKET_SIZE]]))
        if len(calls) != len(expected):
            raise ResearchError("semantic checkpoint call lineage is incomplete")
        for call, (task, ids) in zip(calls, expected):
            if (not isinstance(call, dict) or call.get("task") != task
                    or call.get("field_ids") != ids or not _text(call.get("call_id"))
                    or not _text(call.get("session_id"))
                    or ("repair_of_call_id" in call and (
                        not _text(call["repair_of_call_id"])
                        or call["repair_of_call_id"] == call["call_id"]))):
                raise ResearchError("semantic checkpoint call lineage is invalid")
    finished = dataset is not None and len(rows) == len(inputs["fields"])
    if record["complete"] != finished or (complete and not finished):
        raise ResearchError("semantic checkpoint completion is inconsistent")
    if not finished and len(rows) % PACKET_SIZE:
        raise ResearchError("semantic checkpoint ends inside a field packet")
    return profile


def _checked_read(path, inputs, *, complete=False):
    if path.is_symlink():
        raise BatchRecoveryRequired("semantic evidence path is symlinked")
    record = read_json(path)
    try:
        validate_record(record, inputs, complete=complete)
    except ResearchError as exc:
        raise BatchRecoveryRequired("saved semantic evidence is invalid") from exc
    return record


def _cache_path(context, inputs):
    # Same captured Dataset directory, content-addressed by exact semantic inputs.
    # No global registry, mutable index or cross-scope fallback.
    return context.batch_dir.parent / ".semantic_profiles" / (fingerprint_json(inputs) + ".json")


def _publish_cache(path, record, inputs):
    try:
        with SingleWriterLock(path.with_suffix(".lock")):
            if path.exists() or path.is_symlink():
                return
            validate_record(record, inputs, complete=True)
            atomic_write_json(path, record)
    except (WriterLockError, OSError, ValueError):
        # Optional reuse must not invalidate the already captured local profile.
        return


def prepare_semantics(context, decisions, identity, *, stopped=lambda: False):
    inputs = semantic_inputs(context)
    path = context.batch_dir / "dataset_semantic_profile.json"
    cache = _cache_path(context, inputs)
    if path.exists() or path.is_symlink():
        record = _checked_read(path, inputs)
    elif not cache.parent.is_symlink() and cache.exists() and not cache.is_symlink():
        # A shared cache is an advisory reuse source. Validate before local copy.
        try:
            record = _checked_read(cache, inputs, complete=True)
        except BatchRecoveryRequired:
            record = None
        if record is not None:
            atomic_write_json(path, record)
    else:
        record = None
    if record is None:
        record = {"contract": PROFILE_CONTRACT, "source_sha256": fingerprint_json(inputs),
                  "origin_research_id": context.research_id, "complete": False,
                  "profile": {"dataset": None, "fields": []}, "analysis_calls": []}
        atomic_write_json(path, record)
    if record["complete"]:
        return copy.deepcopy(record["profile"]), fingerprint_json(record)

    def decide(task, request, ids, validate):
        # Reuse the original request identity. A validated model response is
        # replayable even if its business payload is rejected. The repair
        # context is distinct and deterministic, so resume cannot keep paying
        # for the same rejected decision or bypass the model journal.
        previous = None
        current = request
        for attempt in range(2):
            if stopped():
                raise ResearchError("stopped before semantic analysis")
            result = decisions.decide(task, current, identity=identity)
            lineage = {"task": task, "field_ids": ids, "call_id": result.call_id,
                       "session_id": result.identity.session_id}
            try:
                accepted = validate(result.decision)
            except ResearchError as exc:
                logger.warning(
                    "Semantic decision rejected stage=%s packet=%s fields=%s attempt=%s "
                    "call_id=%s reason=%s",
                    task, request.get("round_index", -1), len(ids), attempt + 1,
                    result.call_id, str(exc),
                )
                if attempt:
                    raise SemanticDecisionRejected(task, str(exc)) from exc
                previous = result.call_id
                current = {
                    **request,
                    "validation_feedback": {
                        "rejected_call_id": previous,
                        "reason": str(exc),
                        "instruction": (
                            "Return the entire original packet with the exact source-bound "
                            "schema. Correct the reported validation error; use explicit null "
                            "for unsupported attributes. Do not invent or paraphrase source excerpts."
                        ),
                    },
                }
                continue
            if previous is not None:
                lineage["repair_of_call_id"] = previous
            return accepted, lineage

    base = {key: inputs[key] for key in ("dataset_id", "scope", "dataset_description")}
    if record["profile"]["dataset"] is None:
        def validate_dataset(answer):
            row = answer.get("dataset") if isinstance(answer, dict) else None
            _dataset(row, inputs)
            return row

        row, call = decide("analyze_dataset_semantics",
                           {**base, "fields": inputs["fields"],
                            "attribute_keys": list(DATASET_ATTRIBUTES)}, [], validate_dataset)
        record["profile"]["dataset"] = row
        record["analysis_calls"].append(call)
        validate_record(record, inputs)
        atomic_write_json(path, record)
    for offset in range(len(record["profile"]["fields"]), len(inputs["fields"]), PACKET_SIZE):
        packet = inputs["fields"][offset:offset + PACKET_SIZE]
        ids = [item["id"] for item in packet]
        rows, call = decide("analyze_field_semantics", {
            **base, "dataset_semantics": record["profile"]["dataset"],
            "fields": packet, "target_field_ids": ids, "attribute_keys": list(FIELD_ATTRIBUTES),
            "round_index": offset // PACKET_SIZE,
        }, ids, lambda answer: _ordered_fields(answer, packet))
        record["profile"]["fields"].extend(rows)
        record["analysis_calls"].append(call)
        record["complete"] = len(record["profile"]["fields"]) == len(inputs["fields"])
        validate_record(record, inputs)
        atomic_write_json(path, record)
    _publish_cache(cache, record, inputs)
    return copy.deepcopy(record["profile"]), fingerprint_json(record)


def load_semantics(context, expected_sha):
    record = _checked_read(context.batch_dir / "dataset_semantic_profile.json",
                           semantic_inputs(context), complete=True)
    if fingerprint_json(record) != expected_sha:
        raise BatchRecoveryRequired("frozen semantic profile fingerprint changed")
    return copy.deepcopy(record["profile"])
