"""Per-object planning and binding to the exact classification or native definition."""
from alpha_research.domain.profile_build import ProfilePlanConflict, item_id, taxonomy_action
from alpha_research.knowledge.cognition_discovery import sample_context
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from alpha_research.knowledge.profile_semantics import CONTRACT, matches_input, rebind_body, semantic_input
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json


def partition(evidence, rows):
    return {"evidence": evidence, "scope": evidence["scope"], "snapshot_sha256": evidence["sha256"],
            "rows": rows, "cognition_schema_version": 2}


def index_rows(rows):
    index = {row["id"]: row for row in rows}
    if len(rows) != len(index):
        raise ValueError("duplicate profile member")
    return index


def base_item(request, stage, key, source, expected, action, inputs, *, depends=(), **meta):
    return {"item_id": item_id(request.operation_id, stage, key), "stage": stage,
            "key": key.payload(), "source": source, "expected": expected, "action": action,
            "input_sha256": fingerprint_json(inputs), "depends_on": list(depends), **meta}


def rule_input(part, maximum, sample=None):
    for size in range(min(maximum, len(part["rows"])), 0, -1):
        try:
            context = sample_context(part, maximum=size, member_ids=sample)
            unit = part["evidence"]["kind"]
            if unit == "field_catalog":
                context["classification_constraints"] = (
                    "Use economic_object, information_type, measurement_type, statistical_form, calculation_form, "
                    "time_basis, forecast_horizon, event_attribute, unit_basis and field_family when justified. "
                    "Require a shared economic definition for a family. Do not group on an ID prefix or type alone.")
            else:
                context["classification_constraints"] = (
                    "Classify Datasets via id/name/description only, by economic_domain, economic_object, "
                    "data_source, generation_mechanism, information_type, temporal_characteristics, "
                    "indicator_system or research_boundary. Never use field_family.")
            if len(canonical_json_bytes(context)) > 60000:
                raise ValueError("oversized rule sample")
            return context
        except ValueError:
            if size == 1 or sample is not None:
                raise
    raise ValueError("empty rule sample")


def taxonomy_item(request, stage, key, ref, part, saved, projection):
    if saved.get("write_basis") is False:
        raise ProfilePlanConflict("不可使用受限的账号发布版本")
    status = projection["taxonomy_status"]
    action = taxonomy_action(request.mode, status)
    if saved["status"] == "AVAILABLE":
        spec = saved["record"]["body"]["specification"]
        Taxonomy(**spec)
        if request.mode == "reclassify" or (action == "REUSE" and "vocabulary" not in spec):
            action = "RECLASSIFY"
    if action == "UNAVAILABLE":
        raise ValueError("no usable taxonomy rules")
    inputs = (rule_input(part, request.maximum) if action == "BUILD" else
              {"action": action, "catalog_sha256": part["snapshot_sha256"], "expected": saved["sha256"]})
    return base_item(request, stage, key, ref, saved["sha256"], action, inputs,
                     expected_publication=saved.get("publication_no"),
                     sample_ids=[r["id"] for r in inputs.get("members", [])])


def semantic_item(request, stage, key, ref, source, rows, saved, model_sha, *,
                  old_rows=None, family=None, taxonomy_sha256=None, depends=()):
    if saved.get("write_basis") is False:
        raise ProfilePlanConflict("不可使用受限的账号发布版本")
    inputs = semantic_input(key, rows, family=family, taxonomy_sha256=taxonomy_sha256)
    action = "UNKNOWN" if inputs["missing"] else "BUILD"
    proof = None
    if saved["status"] == "AVAILABLE" and request.mode == "build_missing":
        prior = saved["record"]
        body = prior["body"]
        if prior["producer"].startswith(("manual", "human")):
            raise ValueError("manual semantic record requires explicit review")
        if body.get("contract") == CONTRACT and body["model_contract_sha256"] == model_sha:
            if prior["evidence"]["sha256"] == source["sha256"] and matches_input(body, inputs):
                action = "REUSE"
            elif old_rows is not None and not family:
                old = semantic_input(key, old_rows)
                if not matches_input(body, old):
                    raise ValueError("unverifiable prior semantic input")
                if old["context"] == inputs["context"]:
                    proof = rebind_body(key, saved, old, inputs, source, model_sha)["rebind"]
                    action = "REBIND"
    return base_item(request, stage, key, ref, saved["sha256"], action, inputs["context"],
                     expected_publication=saved.get("publication_no"),
                     proof=proof, definition_sha256=inputs["source_definition_sha256"],
                     taxonomy_sha256=taxonomy_sha256, depends=depends, sample_ids=inputs["representative_ids"])


def families_for(part, saved):
    view = TaxonomyQuery.project(part, "dataset_taxonomy", saved)
    if view["taxonomy_status"] != "PROPOSED":
        raise ProfilePlanConflict("字段族需要当前有效的分类版本")
    profiles = view["classified_profiles"]
    if profiles["contract"] != "classified_profiles_v2":
        raise ProfilePlanConflict("旧版分类需要先重分类以固定字段族证据")
    return {f["family_id"]: f for f in profiles["field_families"]}


def family_items(request, ref, part, rows, taxonomy_sha, families, reader, model_sha, depends=()):
    items = []
    for family_id, family in sorted(families.items()):
        key = KnowledgeKey.from_evidence(part["evidence"], "field_family_semantics", family_id)
        try:
            saved = reader.latest(key)
            item = semantic_item(request, "family_semantics", key, ref, part["evidence"], rows, saved,
                                 model_sha, family=family, taxonomy_sha256=taxonomy_sha, depends=depends)
        except (KeyError, TypeError, RuntimeError, OSError, ValueError):
            item = base_item(request, "family_semantics", key, ref, None, "UNAVAILABLE", {},
                             sample_ids=[], depends=depends, reason="FAMILY_EVIDENCE_UNAVAILABLE")
        items.append(item)
    return items
