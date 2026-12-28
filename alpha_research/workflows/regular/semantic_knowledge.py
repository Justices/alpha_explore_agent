"""Project the frozen per-field knowledge of an archived semantic request."""

from alpha_research.workflows.regular.errors import ResearchError

DIRECT = "semantic_direct_decision_v1"
FIELD = "analyze_field_semantics"
_PACK_KEYS = {"schema_version", "task", "l1_rules", "l2_field_notes",
              "l2_operator_notes", "l2_lookup_gaps", "l3_evidence"}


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
