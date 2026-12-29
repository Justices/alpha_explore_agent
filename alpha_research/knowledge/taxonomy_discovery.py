"""Data cognition semantic rule discovery over the recorded decision port."""
from alpha_research.knowledge.cognition_discovery import CognitionDecisionPort, sample_context, discovery_result, evidence_limitations
from alpha_research.knowledge.intelligence_contracts import text_value
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.semantic_claims import semantic_profile


class TaxonomyDiscovery:
    def __init__(self, decisions: CognitionDecisionPort):
        self.decisions = decisions

    def discover(self, partition, *, maximum=100):
        context = sample_context(partition, maximum=maximum)
        result = self.propose_rules(partition, context)
        taxonomy = Taxonomy(**result["specification"])
        return {**result, "classification": taxonomy.classify(partition["rows"])}

    def propose_rules(self, partition, context):
        """Validate rules against the actual model sample before full classification."""
        if (context["kind"] != partition["evidence"]["kind"] or context["scope"] != partition["scope"]
                or context["catalog_sha256"] != partition["snapshot_sha256"]
                or context["total_count"] != len(partition["rows"])):
            raise ValueError("rule discovery input differs from catalog")
        if not context["members"]:
            raise ValueError("no platform members available")
        versioned = partition.get("cognition_schema_version") in (2, 3)
        task = "discover_data_taxonomy_v2" if versioned else "discover_data_taxonomy"
        decision, lineage = discovery_result(self.decisions, task, context)
        expected = {"rules", "exclusive_axes", "rationale", "limitations"}
        if versioned:
            expected.add("semantic_profile")
        if set(decision) != expected:
            raise ValueError("invalid taxonomy discovery response")
        text_value(decision["rationale"], 4000)
        evidence_limitations(decision["limitations"])
        rules = decision["rules"]
        if not isinstance(rules, list) or len(rules) > 256:
            raise ValueError("invalid discovered rules")
        checked = []
        for rule in rules:
            if not isinstance(rule, dict) or set(rule) != {"id", "axis", "label", "attribute", "matcher", "value"}:
                raise ValueError("invalid discovered rule shape")
            if context["kind"] != "field_catalog" and rule["axis"] == "field_family":
                raise ValueError("field family axis requires a field partition")
            if context["kind"] == "dataset_scope_catalog" and rule["attribute"] not in ("id", "name", "description"):
                raise ValueError("unsupported Dataset classification attribute")
            checked.append({**rule, "source_ref": "model-call:" + lineage["call_id"],
                            "source_sha256": lineage["decision_sha256"]})
        taxonomy = Taxonomy(checked, exclusive_axes=decision["exclusive_axes"])
        # Reject patterns the model could not ground even in the provided sample.
        sampled = taxonomy.classify(context["members"])
        supported = {rule_id for tags in sampled["assignments"].values()
                     for tag in tags for rule_id in tag["rule_ids"]}
        if supported != {rule["id"] for rule in checked}:
            raise ValueError("discovered rule has no supporting sample member")
        result = {"status": "PROPOSED", "specification": taxonomy.specification(),
                "lineage": lineage, "rationale": decision["rationale"],
                "limitations": decision["limitations"], "sample_count": context["sample_count"],
                "total_count": context["total_count"], "sample_complete": context["sample_complete"],
                "catalog_sha256": context["catalog_sha256"]}
        if versioned:
            result["semantic_profile"] = semantic_profile(decision["semantic_profile"], {row["id"] for row in context["members"]})
            result["knowledge_hints"] = context["optional_knowledge"]
        return result
