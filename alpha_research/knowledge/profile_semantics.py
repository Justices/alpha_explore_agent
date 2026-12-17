"""Deterministic model-visible inputs and proofs over verified archived definitions."""
from alpha_research.domain.profile_semantic_schema import (
    CONTRACT, INPUT, ENTITIES, validate_claims, validate_semantic_body, verification_sha,
)
from alpha_research.state.fingerprint import fingerprint_json, canonical_json_bytes

ATTRIBUTES = ("id", "name", "description", "type", "units", "updateFrequency", "publicationLag",
              "horizon", "period", "source", "generationMechanism")


def native(row, entity):
    value = {k: row[k] for k in ATTRIBUTES if row.get(k) is not None}
    if entity == "dataset":
        for name in ("category", "subcategory"):
            category = row.get(name)
            if isinstance(category, dict):
                value[name] = {k: category[k] for k in ("id", "name") if k in category}
            elif isinstance(category, str):
                value[name] = category
    if len(canonical_json_bytes(value)) > 8192:
        raise ValueError("semantic member byte limit exceeded")
    return value


def semantic_input(key, rows, *, family=None, taxonomy_sha256=None):
    """Rows are indexed once per verified catalog. Volatile statistics stay outside model input."""
    entity = ENTITIES[key.kind]
    dependencies, details, controls = [], {}, []
    if entity == "family":
        if not family or family["family_id"] != key.entity_id:
            raise ValueError("unverified field family")
        dependencies = [{"kind": "dataset_taxonomy", "sha256": taxonomy_sha256,
                         "key": {**key.payload(), "kind": "dataset_taxonomy", "entity_id": "default"}}]
        ids = family["representative_ids"]
        controls = [native(rows[i], "field") for i in family["counterexample_ids"]]
        details = {k: family[k] for k in ("label", "definition", "member_count", "selection",
                                          "variant_count", "unsampled_variants")}
        definition = fingerprint_json(family)
    else:
        ids = [key.entity_id]
        definition = fingerprint_json(rows[key.entity_id])
    examples = [native(rows[i], entity) for i in ids]
    if any(row["id"] != i for row, i in zip(examples, ids)):
        raise ValueError("semantic source identity mismatch")
    context = {"input_contract": INPUT, "scope": key.scope, "entity_type": entity,
               "entity_id": key.entity_id, "source_ref": {"dataset_id": key.dataset_id, "origin": key.origin},
               "member_evidence": examples, "counterexamples": controls,
               "family": details, "dependency_refs": dependencies}
    while len(canonical_json_bytes(context)) > 59800:
        if len(examples) > 1:
            examples.pop()
            details["unsampled_variants"] = max(0, details["variant_count"] - len(examples))
        elif len(controls) > 1:
            controls.pop()
        else:
            raise ValueError("semantic context exceeds byte limit")
    digest = fingerprint_json(context)
    missing = not any(any(isinstance(r.get(k), str) and r[k].strip() for k in ("description", "name"))
                      for r in examples)
    return {"context": {**context, "semantic_input_sha256": digest},
            "representative_ids": [r["id"] for r in examples], "dependencies": dependencies,
            "source_definition_sha256": definition, "semantic_input_sha256": digest,
            "missing": missing}


def body_for(key, inputs, model_sha, decision=None, lineage=None):
    entity = ENTITIES[key.kind]
    if inputs["missing"] != (decision is None):
        raise ValueError("unexpected decision for semantic input")
    result = decision if decision is not None else {"claims": [], "limitations": []}
    claims = validate_claims(entity, inputs["representative_ids"], result)
    return {"contract": CONTRACT, "input_contract": INPUT, "entity_type": entity, "entity_id": key.entity_id,
            "model_contract_sha256": model_sha, "claims": claims, "limitations": result["limitations"],
            "evaluation": "PROPOSED" if claims else "UNKNOWN", "lineage": lineage,
            "reason": None if claims else "DESCRIPTION_UNAVAILABLE" if inputs["missing"] else "NO_SUPPORTED_CLAIMS",
            "observations_status": "UNKNOWN", "rebind": None,
            **{k: inputs[k] for k in ("semantic_input_sha256", "source_definition_sha256",
                                       "representative_ids", "dependencies")}}


def matches_input(body, inputs):
    return (body.get("contract") == CONTRACT and all(body[k] == inputs[k] for k in
            ("semantic_input_sha256", "source_definition_sha256", "dependencies", "representative_ids"))
            and inputs["missing"] == (body["reason"] == "DESCRIPTION_UNAVAILABLE")
            and (not body["lineage"] or body["lineage"]["context_sha256"] == fingerprint_json(inputs["context"])))


def rebind_body(key, prior, old_input, new_input, evidence, model_sha):
    record = prior["record"]
    body = record["body"]
    if (record["key"] != key.payload() or fingerprint_json(record) != prior["sha256"]
            or not matches_input(body, old_input) or old_input["context"] != new_input["context"]
            or model_sha != body["model_contract_sha256"]):
        raise ValueError("semantic input equivalence not proven")
    proof = {"previous_record_sha256": prior["sha256"], "previous_catalog_sha256": record["evidence"]["sha256"],
             "new_catalog_sha256": evidence["sha256"], "semantic_input_sha256": new_input["semantic_input_sha256"]}
    updated = {**body, "source_definition_sha256": new_input["source_definition_sha256"], "rebind": proof}
    proof["verification_sha256"] = verification_sha(updated, proof, key)
    validate_semantic_body(key, evidence, updated)
    return updated
