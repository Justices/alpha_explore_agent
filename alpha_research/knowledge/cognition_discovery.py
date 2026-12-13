"""Independent bounded semantic discovery; model output is a proposal only.

The caller injects a recorded decision port. This module neither constructs
a provider nor acquires execution resources. No data taxonomy is required
by research direction discovery.
"""
from typing import Protocol
from alpha_research.knowledge.intelligence_contracts import text_value
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.research_intelligence import direction_body
from alpha_research.state.fingerprint import fingerprint_json, canonical_json_bytes


class CognitionDecisionPort(Protocol):
    def decide(self, task: str, context: dict) -> dict: ...


def sample_context(partition, *, maximum=100):
    if type(maximum) is not int or not 1 <= maximum <= 100:
        raise ValueError("invalid cognition sample size")
    rows = sorted(partition["rows"], key=lambda row: row["id"])
    # Spread the sample across the sorted catalog rather than take its first family.
    count = min(maximum, len(rows))
    selected = [rows[i * len(rows) // count] for i in range(count)] if count else []
    members = []
    for row in selected:
        item = {"id": row["id"]}
        for attr in ("name", "description", "type", "units"):
            value = row.get(attr)
            if isinstance(value, str):
                item[attr] = value
        if len(canonical_json_bytes(item)) > 8192:
            raise ValueError("single member exceeds cognition evidence limit")
        members.append(item)
    context = {"catalog_sha256": partition["snapshot_sha256"],
               "scope": partition["scope"], "target": partition["evidence"].get("dataset_id")
               or partition["evidence"].get("category_id"),
               "kind": partition["evidence"]["kind"], "members": members,
               "sample_count": len(members), "total_count": len(rows),
               "sample_complete": len(members) == len(rows)}
    if len(canonical_json_bytes(context)) > 60000:
        raise ValueError("cognition sample exceeds evidence budget; choose a smaller sample")
    return context


def _result(decisions, task, context):
    result = decisions.decide(task, context)
    if not isinstance(result, dict) or set(result) != {"decision", "call_id", "research_id"}:
        raise ValueError("recorded cognition decision required")
    text_value(result["call_id"], 120)
    text_value(result["research_id"], 512)
    if not isinstance(result["decision"], dict):
        raise ValueError("invalid cognition decision")
    return result["decision"], {"call_id": result["call_id"], "research_id": result["research_id"],
                               "decision_sha256": fingerprint_json(result["decision"]),
                               "context_sha256": fingerprint_json(context)}


def _limitations(values):
    if not isinstance(values, list) or len(values) > 32:
        raise ValueError("invalid cognition limitations")
    for item in values:
        text_value(item, 2000)
    return values


class TaxonomyDiscovery:
    def __init__(self, decisions: CognitionDecisionPort):
        self.decisions = decisions

    def discover(self, partition, *, maximum=100):
        context = sample_context(partition, maximum=maximum)
        if not context["members"]:
            raise ValueError("no platform members available")
        decision, lineage = _result(self.decisions, "discover_data_taxonomy", context)
        if set(decision) != {"rules", "exclusive_axes", "rationale", "limitations"}:
            raise ValueError("invalid taxonomy discovery response")
        text_value(decision["rationale"], 4000)
        _limitations(decision["limitations"])
        rules = decision["rules"]
        if not isinstance(rules, list) or len(rules) > 256:
            raise ValueError("invalid discovered rules")
        checked = []
        for rule in rules:
            if not isinstance(rule, dict) or set(rule) != {"id", "axis", "label", "attribute", "matcher", "value"}:
                raise ValueError("invalid discovered rule shape")
            checked.append({**rule, "source_ref": "model-call:" + lineage["call_id"],
                            "source_sha256": lineage["decision_sha256"]})
        taxonomy = Taxonomy(checked, exclusive_axes=decision["exclusive_axes"])
        # Reject patterns the model could not ground even in the provided sample.
        sampled = taxonomy.classify(context["members"])
        supported = {rule_id for tags in sampled["assignments"].values()
                     for tag in tags for rule_id in tag["rule_ids"]}
        if supported != {rule["id"] for rule in checked}:
            raise ValueError("discovered rule has no supporting sample member")
        return {"status": "PROPOSED", "specification": taxonomy.specification(),
                "classification": taxonomy.classify(partition["rows"]),
                "lineage": lineage, "rationale": decision["rationale"],
                "limitations": decision["limitations"], "sample_count": context["sample_count"],
                "total_count": context["total_count"], "sample_complete": context["sample_complete"],
                "catalog_sha256": context["catalog_sha256"]}


class ResearchDirectionDiscovery:
    def __init__(self, decisions: CognitionDecisionPort):
        self.decisions = decisions

    def discover(self, partition, *, maximum=100):
        if partition["evidence"]["kind"] != "field_catalog":
            raise ValueError("research directions require a platform field partition")
        context = sample_context(partition, maximum=maximum)
        if not context["members"]:
            raise ValueError("no platform fields available")
        decision, lineage = _result(self.decisions, "discover_research_directions", context)
        if set(decision) != {"directions", "limitations"}:
            raise ValueError("invalid research discovery response")
        _limitations(decision["limitations"])
        directions = decision["directions"]
        if not isinstance(directions, list) or len(directions) > 32:
            raise ValueError("invalid discovered directions")
        field_ids = {row["id"] for row in context["members"]}
        seen, checked = set(), []
        for item in directions:
            if not isinstance(item, dict) or "id" not in item:
                raise ValueError("invalid discovered direction")
            identifier = text_value(item["id"], 120)
            if identifier in seen:
                raise ValueError("duplicate discovered direction")
            seen.add(identifier)
            checked.append({"id": identifier,
                            **direction_body({key: value for key, value in item.items() if key != "id"}, field_ids)})
        return {"status": "PROPOSED", "directions": checked, "lineage": lineage,
                "limitations": decision["limitations"], "sample_count": context["sample_count"],
                "total_count": context["total_count"], "sample_complete": context["sample_complete"],
                "catalog_sha256": context["catalog_sha256"]}
