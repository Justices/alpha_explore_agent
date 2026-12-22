from alpha_research.workflows.regular.field_diagnostics import project_field_diagnostics
from alpha_research.state.fingerprint import fingerprint_json

from alpha_research.workflows.regular.errors import (
    ResearchError,
)

from alpha_research.observability import get_logger

from alpha_research.workflows.regular.field_catalog import _field_summaries, optional_field_metadata

from alpha_research.workflows.regular.semantic_evidence import (
    require_source_descriptions, _text,
)

from alpha_research.workflows.regular.semantic_contracts import (
    PROFILE_CONTRACT, PACKET_SIZE, STABLE_REQUEST_POLICY, FIELD_ATTRIBUTES, _diagnostic_projection,
    _dataset_request, stable_semantic_inputs, _dataset, _fields,
)

logger = get_logger(__name__)

def semantic_definition_inputs(context):
    """Stable source facts for historical mechanism identity, independent of probes."""
    description = context.dataset_selection.get("description")
    require_source_descriptions(description, context.fields, allow_missing=optional_field_metadata(context))
    return {"contract": PROFILE_CONTRACT, "dataset_id": context.dataset_id,
            "scope": context.scope, "dataset_description": description,
            "fields": _field_summaries(context.fields)}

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

def semantic_inputs(context):
    from alpha_research.workflows.regular.semantic_field_plan import POLICY
    independent = getattr(context, "semantic_request_policy", None) == POLICY
    if independent and not _text(getattr(context, "memory_account_namespace", None)):
        raise ResearchError("independent semantic policy requires account identity")
    return {**semantic_definition_inputs(context), **project_field_diagnostics(context),
            **({"field_metadata_policy": context.field_metadata_policy} if optional_field_metadata(context) else {}),
            **({"semantic_request_policy": POLICY, "semantic_account_namespace": context.memory_account_namespace}
               if independent else {})}
