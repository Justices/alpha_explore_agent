"""Freeze the model route and the exact semantic knowledge before dispatch.

Direct offline decision adapters have no injected knowledge; the managed
ResearchReasoner supplies the real L1/L2/L3 pack and route fingerprint.
"""
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired

BOUND = "semantic_knowledge_route_v1"
DIRECT = "semantic_direct_decision_v1"
DATASET = "analyze_dataset_semantics"
FIELD = "analyze_field_semantics"
_TASKS = (DATASET, FIELD)
_PACK_KEYS = {"schema_version", "task", "l1_rules", "l2_field_notes",
              "l2_operator_notes", "l2_lookup_gaps", "l3_evidence"}


def _method(decisions, name):
    # Do not mistake dynamically manufactured Mock attributes for a supported
    # adapter contract. Managed Reasoner defines both methods explicitly.
    return getattr(decisions, name) if callable(getattr(type(decisions), name, None)) else None


def _digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _check_pack(pack, task, ids):
    if (not isinstance(pack, dict) or set(pack) != _PACK_KEYS
            or type(pack.get("schema_version")) is not int or pack["schema_version"] != 1
            or pack.get("task") != task
            or any(not isinstance(pack.get(key), list) for key in
                   ("l1_rules", "l2_field_notes", "l2_operator_notes", "l3_evidence"))):
        raise ResearchError("frozen semantic knowledge pack invalid")
    notes = pack["l2_field_notes"]
    gaps = pack.get("l2_lookup_gaps")
    if (any(not isinstance(row, dict) or not isinstance(row.get("field_id"), str)
            or row["field_id"] not in ids for row in notes)
            or len({row["field_id"] for row in notes}) != len(notes)
            or not isinstance(gaps, dict) or set(gaps) != {"field_ids", "operator_names"}
            or not isinstance(gaps["field_ids"], list) or not isinstance(gaps["operator_names"], list)
            or gaps["field_ids"] != sorted(set(ids) - {row["field_id"] for row in notes if not row.get("reference_only")})):
        raise ResearchError("frozen semantic field knowledge coverage invalid")


def validate_environment(environment, ids):
    if environment == {"contract": DIRECT}:
        return environment
    if (not isinstance(environment, dict) or set(environment) != {"contract", *_TASKS}
            or environment.get("contract") != BOUND):
        raise ResearchError("frozen semantic environment invalid")
    for task in _TASKS:
        stage = environment[task]
        if (not isinstance(stage, dict) or set(stage) != {"route_sha256", "knowledge_pack"}
                or not _digest(stage["route_sha256"])):
            raise ResearchError("frozen semantic model route invalid")
        _check_pack(stage["knowledge_pack"], task, ids if task == FIELD else [])
    return environment


def capture_environment(decisions, dataset_request, field_request):
    capture = _method(decisions, "capture_semantic_environment")
    if capture is None:
        return {"contract": DIRECT}
    if _method(decisions, "decide_frozen_semantics") is None:
        raise ResearchError("semantic adapter cannot execute frozen knowledge")
    environment = {"contract": BOUND, DATASET: capture(DATASET, dataset_request),
                   FIELD: capture(FIELD, field_request)}
    return validate_environment(environment, field_request["target_field_ids"])


def check_adapter(decisions, environment):
    managed = _method(decisions, "capture_semantic_environment") is not None
    if managed != (environment.get("contract") == BOUND):
        raise BatchRecoveryRequired("semantic decision adapter differs from frozen environment")
    if managed and _method(decisions, "decide_frozen_semantics") is None:
        raise BatchRecoveryRequired("frozen semantic decision adapter unavailable")


def project_pack(pack, ids):
    return {**pack, "l2_field_notes": [row for row in pack["l2_field_notes"] if row["field_id"] in ids],
            "l2_lookup_gaps": {**pack["l2_lookup_gaps"],
                               "field_ids": [field for field in pack["l2_lookup_gaps"]["field_ids"] if field in ids]}}


def enrich_request(request, environment, task):
    if environment is None or environment.get("contract") == DIRECT:
        return request
    stage = environment[task]
    ids = request.get("target_field_ids", []) if task == FIELD else []
    pack = project_pack(stage["knowledge_pack"], ids)
    _check_pack(pack, task, ids)
    return {**request, "semantic_route_sha256": stage["route_sha256"], "knowledge_pack": pack}


def dispatch(decisions, task, request, *, identity):
    if "semantic_route_sha256" in request:
        method = _method(decisions, "decide_frozen_semantics")
        if method is None:
            raise BatchRecoveryRequired("frozen semantic decision adapter unavailable")
        return method(task, request, identity=identity)
    return decisions.decide(task, request, identity=identity)


def checked_environment(record, inputs):
    environment = validate_environment(record.get("semantic_environment"), [row["id"] for row in inputs["fields"]])
    if record.get("semantic_environment_sha256") != fingerprint_json(environment):
        raise ResearchError("frozen semantic environment fingerprint changed")
    return environment
