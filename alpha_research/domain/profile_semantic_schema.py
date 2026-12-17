"""Closed model output and stored inference schemas shared by knowledge and prompts."""
import re

from alpha_research.state.fingerprint import fingerprint_json

CONTRACT = "object_semantics_v2"
INPUT = "profile_input_v1"
ENTITIES = {"dataset_semantics": "dataset", "field_semantics": "field", "field_family_semantics": "family"}
TASKS = {"dataset": "discover_dataset_semantics_v2", "field": "discover_field_semantics_v2",
         "family": "discover_family_semantics_v1"}
_COMMON = {"economic_domain", "economic_object", "information_type", "information_characteristics",
           "time_basis", "generation_mechanism", "unit_basis", "quality_risks", "research_opportunities"}
_FIELD = _COMMON | {"measurement_type", "statistical_form", "calculation_form", "forecast_horizon",
                    "event_attribute", "update_frequency", "publication_lag"}
AXES = {"dataset": _COMMON | {"data_source", "temporal_characteristics", "indicator_system",
                              "naming_conventions", "research_boundary"},
        "field": _FIELD, "family": _FIELD | {"shared_definition", "inclusion", "exclusion",
                                             "variants", "non_shared_attributes"}}


def _text(v, maximum):
    if not isinstance(v, str) or not v.strip() or len(v) > maximum:
        raise ValueError("invalid semantic text")


def _digest(v):
    if not isinstance(v, str) or not re.fullmatch(r"[a-f0-9]{64}", v):
        raise ValueError("invalid semantic digest")


def _shape(v, keys):
    if not isinstance(v, dict) or set(v) != set(keys.split()):
        raise ValueError("invalid semantic payload")


def _members(ids):
    if not isinstance(ids, list) or not 1 <= len(ids) <= 12:
        raise ValueError("invalid representative count")
    for name in ids:
        _text(name, 120)
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate semantic support")


def validate_claims(entity, members, decision):
    _shape(decision, "claims limitations")
    claims, limits = decision["claims"], decision["limitations"]
    if not isinstance(claims, list) or len(claims) > 24 or not isinstance(limits, list) or len(limits) > 32:
        raise ValueError("invalid claim counts")
    for limit in limits:
        _text(limit, 1000)
    seen, checked = set(), []
    for claim in claims:
        _shape(claim, "axis statement limitations support_member_ids")
        _text(claim["statement"], 1200)
        _text(claim["limitations"], 1000)
        _members(claim["support_member_ids"])
        axis = claim["axis"]
        if (not isinstance(axis, str) or axis not in AXES[entity] or axis in seen
                or not set(claim["support_member_ids"]) <= set(members)):
            raise ValueError("unsupported semantic inference")
        seen.add(axis)
        checked.append({**claim, "evidence_kind": "SEMANTIC_INFERRED", "status": "PROPOSED"})
    return checked


def validate_semantic_body(key, evidence, body):
    _shape(body, "contract entity_type entity_id source_definition_sha256 semantic_input_sha256 "
           "input_contract model_contract_sha256 dependencies evaluation claims limitations reason "
           "lineage rebind observations_status representative_ids")
    entity = ENTITIES.get(key.kind)
    members = body["representative_ids"]
    _members(members)
    if (not entity or entity != body["entity_type"] or body["entity_id"] != key.entity_id
            or body["contract"] != CONTRACT or body["input_contract"] != INPUT
            or body["observations_status"] != "UNKNOWN"
            or (entity != "family" and members != [key.entity_id])
            or (entity == "dataset" and (key.dataset_id != key.entity_id
                                         or evidence["kind"] != "dataset_scope_catalog"))):
        raise ValueError("semantic identity mismatch")
    for name in ("source_definition_sha256", "semantic_input_sha256", "model_contract_sha256"):
        _digest(body[name])
    deps = body["dependencies"]
    if not isinstance(deps, list) or len(deps) != int(entity == "family"):
        raise ValueError("unexpected semantic dependencies")
    if entity == "family":
        _digest(key.entity_id)
        dependency = deps[0]
        _shape(dependency, "kind key sha256")
        _digest(dependency["sha256"])
        if (dependency["kind"] != "dataset_taxonomy"
                or dependency["key"] != {**key.payload(), "kind": "dataset_taxonomy", "entity_id": "default"}):
            raise ValueError("invalid semantic dependency")
    if not isinstance(body["claims"], list) or any(not isinstance(c, dict) for c in body["claims"]):
        raise ValueError("invalid stored claims")
    raw = [{k: v for k, v in c.items() if k not in ("evidence_kind", "status")} for c in body["claims"]]
    if body["claims"] != validate_claims(entity, members, {"claims": raw, "limitations": body["limitations"]}):
        raise ValueError("invalid semantic evidence kind")
    reason, lineage = body["reason"], body["lineage"]
    if (body["evaluation"] != ("PROPOSED" if raw else "UNKNOWN")
            or (raw and reason is not None)
            or (not raw and reason not in ("DESCRIPTION_UNAVAILABLE", "NO_SUPPORTED_CLAIMS"))
            or (lineage is None) != (reason == "DESCRIPTION_UNAVAILABLE")):
        raise ValueError("invalid evaluation or missing receipt")
    if lineage is not None:
        _shape(lineage, "call_id research_id decision_sha256 context_sha256")
        _text(lineage["call_id"], 120)
        _text(lineage["research_id"], 512)
        _digest(lineage["context_sha256"])
        if lineage["decision_sha256"] != fingerprint_json({"claims": raw, "limitations": body["limitations"]}):
            raise ValueError("claims differ from recorded decision")
    proof = body["rebind"]
    if proof is not None:
        _shape(proof, "previous_record_sha256 previous_catalog_sha256 new_catalog_sha256 "
               "semantic_input_sha256 verification_sha256")
        for digest in proof.values():
            _digest(digest)
        if (proof["semantic_input_sha256"] != body["semantic_input_sha256"]
                or proof["previous_catalog_sha256"] == proof["new_catalog_sha256"]
                or proof["new_catalog_sha256"] != evidence["sha256"]
                or proof["verification_sha256"] != verification_sha(body, proof, key)):
            raise ValueError("invalid semantic equivalence proof")


def verification_sha(body, proof, key):
    return fingerprint_json([key.payload(), body["source_definition_sha256"], body["model_contract_sha256"],
                             body["dependencies"], body["lineage"],
                             {k: v for k, v in proof.items() if k != "verification_sha256"}])
