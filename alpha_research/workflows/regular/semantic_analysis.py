"""Bounded, recoverable economic semantics before hypothesis selection."""
import copy

from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.workflows.regular.errors import (
    ResearchError, BatchRecoveryRequired, SemanticDecisionRejected,
)
from alpha_research.observability import get_logger
from alpha_research.progress import write_pipeline_progress
from alpha_research.workflows.regular.field_catalog import _field_summaries, optional_field_metadata
from alpha_research.workflows.regular.field_diagnostics import project_field_diagnostics
from alpha_research.workflows.regular.semantic_evidence import (
    SEMANTIC_ROLES, require_source_descriptions, _check_semantic_row, _text,
)

logger = get_logger(__name__)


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


def semantic_definition_inputs(context):
    """Stable source facts for historical mechanism identity, independent of probes."""
    description = context.dataset_selection.get("description")
    require_source_descriptions(description, context.fields, allow_missing=optional_field_metadata(context))
    return {"contract": PROFILE_CONTRACT, "dataset_id": context.dataset_id,
            "scope": context.scope, "dataset_description": description,
            "fields": _field_summaries(context.fields)}


def semantic_inputs(context):
    from alpha_research.workflows.regular.semantic_field_plan import POLICY
    independent = getattr(context, "semantic_request_policy", None) == POLICY
    if independent and not _text(getattr(context, "memory_account_namespace", None)):
        raise ResearchError("independent semantic policy requires account identity")
    return {**semantic_definition_inputs(context), **project_field_diagnostics(context),
            **({"field_metadata_policy": context.field_metadata_policy} if optional_field_metadata(context) else {}),
            **({"semantic_request_policy": POLICY, "semantic_account_namespace": context.memory_account_namespace}
               if independent else {})}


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


def validate_record(record, inputs, *, complete=False):
    if (not isinstance(record, dict) or record.get("contract") != PROFILE_CONTRACT
            or record.get("source_sha256") != fingerprint_json(inputs)
            or not _text(record.get("origin_research_id"))
            or type(record.get("complete")) is not bool):
        raise ResearchError("semantic checkpoint does not match captured sources")
    from alpha_research.workflows.regular.semantic_field_plan import POLICY, validate_field_record
    policy = record.get("request_policy")
    if (policy == POLICY) != (inputs.get("semantic_request_policy") == POLICY):
        raise ResearchError("semantic checkpoint request policy changed")
    if policy is not None:
        origin = record.get("origin_inputs")
        if (policy not in (STABLE_REQUEST_POLICY, POLICY) or not isinstance(origin, dict)
                or not isinstance(origin.get("fields"), list)
                or any(not isinstance(row, dict) for row in origin["fields"])
                or record.get("origin_source_sha256") != fingerprint_json(origin)
                or stable_semantic_inputs(origin) != stable_semantic_inputs(inputs)):
            raise ResearchError("semantic request source provenance changed")
    if policy == POLICY:
        try:
            return validate_field_record(record, inputs, complete=complete)
        except (KeyError, TypeError, ValueError) as exc:
            raise ResearchError("independent semantic evidence is malformed") from exc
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
            if "dataset_cache_origin" in call or "dataset_request_sha256" in call:
                if (task != "analyze_dataset_semantics" or policy != STABLE_REQUEST_POLICY
                        or not _text(call.get("dataset_cache_origin"))
                        or call.get("dataset_request_sha256") != fingerprint_json(
                            _dataset_request(stable_semantic_inputs(inputs)))):
                    raise ResearchError("semantic Dataset reuse fingerprint changed")
            if "packet_cache_origin" in call or "packet_request_sha256" in call:
                if task != "analyze_field_semantics" or policy != STABLE_REQUEST_POLICY:
                    raise ResearchError("unexpected semantic packet reuse")
                offset = next(i for i, item in enumerate(inputs["fields"]) if item["id"] == ids[0])
                stable_inputs = stable_semantic_inputs(inputs)
                request = {
                    **{key: stable_inputs[key] for key in ("dataset_id", "scope", "dataset_description", "field_metadata_policy") if key in stable_inputs},
                    "dataset_semantics": dataset,
                    "fields": stable_inputs["fields"][offset:offset + PACKET_SIZE],
                    "target_field_ids": ids, "attribute_keys": list(FIELD_ATTRIBUTES),
                    **_diagnostic_projection(stable_inputs, ids),
                    "round_index": offset // PACKET_SIZE,
                }
                if (not _text(call.get("packet_cache_origin"))
                        or call.get("packet_request_sha256") != fingerprint_json(request)):
                    raise ResearchError("semantic packet reuse fingerprint changed")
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


def _cache_path(context, inputs, *, stable=False, environment=None):
    # Same Dataset directory only; scope and all stable definitions remain bound.
    key = (fingerprint_json([inputs.get("semantic_request_policy", STABLE_REQUEST_POLICY), stable_semantic_inputs(inputs),
                             *([fingerprint_json(environment)] if environment is not None else [])])
           if stable else fingerprint_json(inputs))
    return context.batch_dir.parent / ".semantic_profiles" / (key + ".json")


def _publish_cache(path, record, inputs):
    try:
        if any(item.is_symlink() for item in (path, *path.parents)):
            return
        with SingleWriterLock(path.with_suffix(".lock")):
            if path.exists() or path.is_symlink():
                return
            validate_record(record, inputs, complete=True)
            atomic_write_json(path, record)
    except (WriterLockError, OSError, ValueError):
        # Optional reuse must not invalidate the already captured local profile.
        return


def _packet_path(context, request):
    digest = fingerprint_json([PACKET_CACHE_CONTRACT, request])
    return context.batch_dir.parent / ".semantic_packets" / (digest + ".json")


def _packet_read(context, request):
    path = _packet_path(context, request)
    try:
        if any(item.is_symlink() for item in (path, *path.parents)) or not path.is_file():
            return None
        record = read_json(path)
        if (not isinstance(record, dict) or record.get("contract") != PACKET_CACHE_CONTRACT
                or record.get("request_sha256") != fingerprint_json(request)
                or record.get("request") != request
                or not _text(record.get("origin_research_id"))):
            return None
        call = record.get("call")
        if (not isinstance(call, dict) or call.get("task") != "analyze_field_semantics"
                or call.get("field_ids") != request["target_field_ids"]
                or not _text(call.get("call_id")) or not _text(call.get("session_id"))):
            return None
        rows = _ordered_fields({"fields": record.get("rows")}, request["fields"])
        if record.get("rows_sha256") != fingerprint_json(rows):
            return None
        return rows, {**call, "packet_cache_origin": record["origin_research_id"],
                      "packet_request_sha256": record["request_sha256"]}
    except (OSError, ValueError, TypeError, KeyError, ResearchError):
        return None


def _packet_publish(context, request, rows, call):
    path = _packet_path(context, request)
    try:
        if any(item.is_symlink() for item in (path, *path.parents)):
            return
        with SingleWriterLock(path.with_suffix(".lock")):
            if path.exists() or path.is_symlink():
                return
            atomic_write_json(path, {
                "contract": PACKET_CACHE_CONTRACT, "request": request,
                "request_sha256": fingerprint_json(request), "rows": rows,
                "rows_sha256": fingerprint_json(rows), "call": call,
                "origin_research_id": context.research_id,
            })
    except (WriterLockError, OSError, ValueError):
        return


def _dataset_cache_path(context, request):
    digest = fingerprint_json([DATASET_CACHE_CONTRACT,
                               getattr(context, "memory_account_namespace", None), request])
    return context.batch_dir.parent / ".semantic_packets" / (digest + ".json")


def _dataset_cache_read(context, request, inputs):
    path = _dataset_cache_path(context, request)
    try:
        if any(item.is_symlink() for item in (path, *path.parents)) or not path.is_file():
            return None
        record = read_json(path)
        if (not isinstance(record, dict) or record.get("contract") != DATASET_CACHE_CONTRACT
                or "account_namespace" not in record
                or record["account_namespace"] != getattr(context, "memory_account_namespace", None)
                or record.get("request") != request
                or record.get("request_sha256") != fingerprint_json(request)
                or not _text(record.get("origin_research_id"))):
            return None
        row, call = record.get("dataset"), record.get("call")
        if (not isinstance(call, dict) or call.get("task") != "analyze_dataset_semantics"
                or call.get("field_ids") != [] or not _text(call.get("call_id"))
                or not _text(call.get("session_id"))
                or ("repair_of_call_id" in call and (
                    not _text(call["repair_of_call_id"]) or call["repair_of_call_id"] == call["call_id"]))
                or record.get("dataset_sha256") != fingerprint_json(row)):
            return None
        _dataset(row, inputs)
        return row, {**call, "dataset_cache_origin": record["origin_research_id"],
                     "dataset_request_sha256": record["request_sha256"]}
    except (OSError, ValueError, TypeError, KeyError, ResearchError):
        return None


def _dataset_cache_publish(context, request, row, call):
    path = _dataset_cache_path(context, request)
    try:
        if any(item.is_symlink() for item in (path, *path.parents)):
            return
        with SingleWriterLock(path.with_suffix(".lock")):
            if path.exists() or path.is_symlink():
                return
            atomic_write_json(path, {
                "contract": DATASET_CACHE_CONTRACT, "request": request,
                "account_namespace": getattr(context, "memory_account_namespace", None),
                "request_sha256": fingerprint_json(request), "dataset": row,
                "dataset_sha256": fingerprint_json(row), "call": call,
                "origin_research_id": context.research_id,
            })
    except (WriterLockError, OSError, ValueError):
        return


def prepare_semantics(context, decisions, identity, *, stopped=lambda: False):
    from alpha_research.workflows.regular.semantic_field_plan import POLICY, finish_fields, _request
    from alpha_research.workflows.regular.semantic_knowledge import (
        DATASET, capture_environment, check_adapter, enrich_request, dispatch,
    )
    inputs = semantic_inputs(context)
    selected_policy = inputs.get("semantic_request_policy", STABLE_REQUEST_POLICY)
    path = context.batch_dir / "dataset_semantic_profile.json"
    resumed = path.exists() or path.is_symlink()
    environment = None
    if resumed:
        record = _checked_read(path, inputs)
        if selected_policy == POLICY:
            environment = record["semantic_environment"]
            check_adapter(decisions, environment)
        cache = _cache_path(context, inputs, stable=True, environment=environment)
    else:
        if selected_policy == POLICY:
            stable_inputs = stable_semantic_inputs(inputs)
            ids = [row["id"] for row in stable_inputs["fields"]]
            environment = capture_environment(decisions, _dataset_request(stable_inputs),
                                              _request(stable_inputs, None, ids, 0))
        cache = _cache_path(context, inputs, stable=True, environment=environment)
        record = None
        # Stable request profiles may be reused when only volatile screening
        # statistics changed. Preserve the original input and model call IDs.
        if not any(item.is_symlink() for item in (cache, *cache.parents)) and cache.is_file():
            try:
                original = read_json(cache)
                if not isinstance(original, dict) or original.get("request_policy") != selected_policy:
                    raise ResearchError("stable semantic cache policy is missing")
                if selected_policy == POLICY and original.get("semantic_environment") != environment:
                    raise ResearchError("semantic cache environment differs")
                origin = original.get("origin_inputs")
                if not isinstance(origin, dict):
                    raise ResearchError("stable semantic cache origin is missing")
                validate_record(original, origin, complete=True)
                candidate = {**original, "source_sha256": fingerprint_json(inputs)}
                validate_record(candidate, inputs, complete=True)
                record = candidate
            except (OSError, ValueError, TypeError, KeyError, ResearchError):
                record = None
        if record is None and selected_policy != POLICY:
            legacy = _cache_path(context, inputs)
            if not any(item.is_symlink() for item in (legacy, *legacy.parents)) and legacy.is_file():
                try:
                    record = _checked_read(legacy, inputs, complete=True)
                except BatchRecoveryRequired:
                    record = None
        if record is not None:
            atomic_write_json(path, record)
    if record is None:
        source_sha = fingerprint_json(inputs)
        record = {"contract": PROFILE_CONTRACT, "source_sha256": source_sha,
                  "request_policy": selected_policy, "origin_inputs": copy.deepcopy(inputs),
                  "origin_source_sha256": source_sha,
                  "origin_research_id": context.research_id, "complete": False,
                  "profile": {"dataset": None, "fields": []}, "analysis_calls": []}
        if environment is not None:
            record["semantic_environment"] = environment
            record["semantic_environment_sha256"] = fingerprint_json(environment)
        validate_record(record, inputs)
        atomic_write_json(path, record)
    workflow = "ppa" if getattr(context, "research_type", None) == "PPA" else "regular"
    write_pipeline_progress("语义画像复用状态", phase="semantic_profile_cache", workflow=workflow,
                            metrics={"cache_hits": int(record["complete"] and not resumed),
                                     "cache_misses": int(not record["complete"] and not resumed),
                                     "saved_reuses": int(resumed)})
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
            result = (dispatch(decisions, task, current, identity=identity)
                      if selected_policy == POLICY else decisions.decide(task, current, identity=identity))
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

    # Preserve exact model fingerprints for already open legacy checkpoints.
    request_inputs = (stable_semantic_inputs(inputs)
                      if record.get("request_policy") in (STABLE_REQUEST_POLICY, POLICY) else inputs)
    base = {key: request_inputs[key] for key in ("dataset_id", "scope", "dataset_description", "field_metadata_policy") if key in request_inputs}
    if record["profile"]["dataset"] is None:
        def validate_dataset(answer):
            row = answer.get("dataset") if isinstance(answer, dict) else None
            _dataset(row, inputs)
            return row

        request = enrich_request(_dataset_request(request_inputs), environment, DATASET)
        if stopped():
            raise ResearchError("stopped before semantic analysis")
        stable = record.get("request_policy") in (STABLE_REQUEST_POLICY, POLICY)
        # An open checkpoint may already have dispatched this exact call.
        cached = _dataset_cache_read(context, request, inputs) if stable and not resumed else None
        if stable and not resumed:
            write_pipeline_progress("Dataset 语义缓存状态", phase="semantic_dataset_cache", workflow=workflow,
                                    metrics={"cache_hits": int(cached is not None),
                                             "cache_misses": int(cached is None)})
        if cached is not None:
            row, call = cached
        else:
            row, call = decide("analyze_dataset_semantics", request, [], validate_dataset)
        record["profile"]["dataset"] = row
        record["analysis_calls"].append(call)
        validate_record(record, inputs)
        atomic_write_json(path, record)
        if stable and cached is None:
            _dataset_cache_publish(context, request, row, call)
    if record.get("request_policy") == POLICY:
        finish_fields(context, inputs, record, decide, path, resumed=resumed, stopped=stopped, workflow=workflow)
        _publish_cache(cache, record, inputs)
        return copy.deepcopy(record["profile"]), fingerprint_json(record)
    for offset in range(len(record["profile"]["fields"]), len(inputs["fields"]), PACKET_SIZE):
        packet = request_inputs["fields"][offset:offset + PACKET_SIZE]
        ids = [item["id"] for item in packet]
        request = {
            **base, "dataset_semantics": record["profile"]["dataset"],
            "fields": packet, "target_field_ids": ids, "attribute_keys": list(FIELD_ATTRIBUTES),
            **_diagnostic_projection(request_inputs, ids),
            "round_index": offset // PACKET_SIZE,
        }
        if stopped():
            raise ResearchError("stopped before semantic analysis")
        stable = record.get("request_policy") == STABLE_REQUEST_POLICY
        # Never replace a possibly started model call in a resumed batch.
        cached = _packet_read(context, request) if stable and not resumed else None
        if stable and not resumed:
            write_pipeline_progress("语义字段包缓存状态", phase="semantic_packet_cache", workflow=workflow,
                                    metrics={"cache_hits": int(cached is not None),
                                             "cache_misses": int(cached is None), "fields": len(ids)})
        if cached is not None:
            rows, call = cached
        else:
            rows, call = decide("analyze_field_semantics", request, ids,
                                lambda answer: _ordered_fields(answer, packet))
        record["profile"]["fields"].extend(rows)
        record["analysis_calls"].append(call)
        record["complete"] = len(record["profile"]["fields"]) == len(inputs["fields"])
        validate_record(record, inputs)
        atomic_write_json(path, record)
        if stable and cached is None:
            _packet_publish(context, request, rows, call)
    cache = _cache_path(context, inputs, stable=record.get("request_policy") == STABLE_REQUEST_POLICY)
    _publish_cache(cache, record, inputs)
    return copy.deepcopy(record["profile"]), fingerprint_json(record)


def load_semantics(context, expected_sha):
    record = _checked_read(context.batch_dir / "dataset_semantic_profile.json",
                           semantic_inputs(context), complete=True)
    if fingerprint_json(record) != expected_sha:
        raise BatchRecoveryRequired("frozen semantic profile fingerprint changed")
    return copy.deepcopy(record["profile"])
