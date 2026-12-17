"""Read exact semantic versions and project optional family evidence."""
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from alpha_research.knowledge.profile_semantics import semantic_input, matches_input

ERRORS = (ValueError, OSError, RuntimeError, KeyError, TypeError)


def current_object(saved, key, source, rows, *, family=None, taxonomy_sha256=None):
    record = saved["record"]
    body = record["body"]
    result = {"sha256": saved["sha256"], "status": "STALE", "claims": [], "reason": None,
              "observations_status": "UNKNOWN"}
    if (record["key"] != key.payload() or record["evidence"] != {**source, "retained": True}
            or not matches_input(body, semantic_input(key, rows, family=family, taxonomy_sha256=taxonomy_sha256))):
        return result
    return {**result, "status": body["evaluation"], "observed_at": source["observed_at"],
            "catalog_sha256": source["sha256"], **{k: body[k] for k in (
                "claims", "limitations", "reason", "dependencies", "lineage", "rebind", "representative_ids",
                "semantic_input_sha256", "source_definition_sha256", "model_contract_sha256")}}


def family_semantics(reader, source, index, family, taxonomy_sha):
    try:
        key = KnowledgeKey.from_evidence(source, "field_family_semantics", family["family_id"])
        saved = reader.latest(key)
        if saved["status"] == "AVAILABLE":
            return current_object(saved, key, source, index, family=family, taxonomy_sha256=taxonomy_sha)
        return {"status": saved["status"], "claims": []}
    except ERRORS:
        return {"status": "UNAVAILABLE", "claims": []}


def profile_hints(reader, part, view):
    """Only use input already pinned by this case. No latest catalog fallback."""
    items = []
    index = {r["id"]: r for r in part["rows"]}
    source = part["evidence"]
    native = part.get("dataset")
    datasets = part.get("dataset_evidence")
    if native and datasets and native["id"] == source["dataset_id"] and all(
            source[k] == datasets[k] for k in ("account_namespace", "scope", "origin")):
        try:
            key = KnowledgeKey.from_evidence(datasets, "dataset_semantics", native["id"])
            saved = reader.latest(key)
            if saved["status"] == "AVAILABLE":
                result = current_object(saved, key, datasets, {native["id"]: native})
                if result["status"] == "PROPOSED":
                    items.append({"kind": key.kind, "dataset_id": key.dataset_id, "sha256": result["sha256"],
                                  "catalog_sha256": datasets["sha256"], "evidence_kind": "SEMANTIC_INFERRED",
                                  "claims": _claims(result)})
        except ERRORS:
            pass
    for family in view.get("classified_profiles", {}).get("field_families", [])[:8]:
        if not family.get("member_ids"):
            continue
        result = family_semantics(reader, source, index, family, view["taxonomy_sha256"])
        if result["status"] == "PROPOSED":
            items.append({"kind": "field_family_semantics", "family_id": family["family_id"],
                          "field_ids": family["member_ids"][:12], "taxonomy_sha256": view["taxonomy_sha256"],
                          "sha256": result["sha256"], "claims": _claims(result),
                          "evidence_kind": "SEMANTIC_INFERRED", "observations_status": "UNKNOWN"})
        if len(items) >= 4:
            break
    return items


def _claims(result):
    return [{"axis": c["axis"], "statement": c["statement"][:240], "limitations": c["limitations"][:160]}
            for c in result["claims"][:2]]
