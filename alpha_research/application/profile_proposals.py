"""Reconstruct a single proposal exclusively from a bound item and immutable evidence."""
from alpha_research.application.profile_items import rule_input, families_for
from alpha_research.domain.profile_build import ProfilePlanConflict
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal
from alpha_research.knowledge.profile_semantics import semantic_input
from alpha_research.knowledge.profile_semantic_discovery import discover_object
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.taxonomy_discovery import TaxonomyDiscovery
from alpha_research.knowledge.taxonomy_publication import classification_proposal
from alpha_research.state.fingerprint import fingerprint_json


def prior_record(reader, key, digest):
    prior = reader.version(key, digest)
    if (prior["status"] != "AVAILABLE" or prior["sha256"] != digest
            or fingerprint_json(prior["record"]) != digest or prior["record"]["key"] != key.payload()):
        raise ProfilePlanConflict("计划引用的历史版本不可读")
    return prior["record"]


def rule_proposal(reader, plan, part, item, key, decisions):
    previous = prior_record(reader, key, item["expected"]) if item["expected"] else None
    spec = previous["body"]["specification"] if previous else {}
    if item["action"] == "BUILD":
        context = rule_input(part, len(item["sample_ids"]), item["sample_ids"])
        if fingerprint_json(context) != item["input_sha256"]:
            raise ProfilePlanConflict("规则发现输入与计划不一致")
        result = TaxonomyDiscovery(decisions).propose_rules(part, context)
        taxonomy = Taxonomy(**result["specification"]).upgraded(spec.get("vocabulary", []))
        discovery = {k: result[k] for k in ("lineage", "rationale", "limitations", "sample_count",
                     "total_count", "sample_complete", "catalog_sha256", "semantic_profile", "knowledge_hints")}
        discovery.update(model_contract_sha256=plan["model"]["sha256"], sample_member_ids=item["sample_ids"])
        producer = "model-discovery"
    else:
        taxonomy = Taxonomy(**spec).upgraded()
        discovery = dict(previous["body"].get("discovery", {}))
        producer = "profile-reclassification"
    discovery["profile_plan"] = {"plan_sha256": plan["state_sha256"], "operation_id": plan["plan_id"],
                                 "mode": plan["request"]["mode"], "reason": plan["request"].get("reason"),
                                 "previous_sha256": item["expected"]}
    return classification_proposal(key, part["evidence"], taxonomy, part["rows"], producer, discovery=discovery)


def object_proposal(reader, plan, part, item, key, rows, decisions, family):
    inputs = semantic_input(key, rows, family=family, taxonomy_sha256=item["taxonomy_sha256"])
    if (fingerprint_json(inputs["context"]) != item["input_sha256"]
            or inputs["source_definition_sha256"] != item["definition_sha256"]
            or inputs["representative_ids"] != item["sample_ids"]):
        raise ProfilePlanConflict("画像对象输入不一致")
    if item["action"] == "REBIND":
        old = prior_record(reader, key, item["expected"])
        proof = item["proof"]
        if (proof["previous_record_sha256"] != item["expected"]
                or proof["previous_catalog_sha256"] != old["evidence"]["sha256"]
                or old["body"]["semantic_input_sha256"] != inputs["semantic_input_sha256"]
                or old["body"]["model_contract_sha256"] != plan["model"]["sha256"]):
            raise ProfilePlanConflict("画像复用证据不一致")
        body = {**old["body"], "source_definition_sha256": item["definition_sha256"], "rebind": proof}
        producer = "profile-rebind"
    else:
        body = discover_object(decisions, key, inputs, plan["model"]["sha256"])
        producer = "profile-discovery" if body["lineage"] else "profile-native-review"
    return proposal(key, part["evidence"], body, producer)


def verified_families(reader, part, digest):
    key = KnowledgeKey.from_evidence(part["evidence"], "dataset_taxonomy", "default")
    return families_for(part, {"status": "AVAILABLE", "sha256": digest,
                               "record": prior_record(reader, key, digest)})
