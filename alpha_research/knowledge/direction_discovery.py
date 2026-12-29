"""Independent research cognition semantic direction discovery."""
from alpha_research.knowledge.cognition_discovery import CognitionDecisionPort, sample_context, discovery_result, evidence_limitations
from alpha_research.knowledge.intelligence_contracts import text_value
from alpha_research.research_intelligence import direction_body


class ResearchDirectionDiscovery:
    def __init__(self, decisions: CognitionDecisionPort):
        self.decisions = decisions

    def discover(self, partition, *, maximum=100):
        if partition["evidence"]["kind"] != "field_catalog":
            raise ValueError("research directions require a platform field partition")
        context = sample_context(partition, maximum=maximum)
        if not context["members"]:
            raise ValueError("no platform fields available")
        versioned = partition.get("cognition_schema_version") in (2, 3)
        decision, lineage = discovery_result(self.decisions, "discover_research_directions_v2" if versioned else "discover_research_directions", context)
        if set(decision) != {"directions", "limitations"}:
            raise ValueError("invalid research discovery response")
        evidence_limitations(decision["limitations"])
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
        result = {"status": "PROPOSED", "directions": checked, "lineage": lineage,
                "limitations": decision["limitations"], "sample_count": context["sample_count"],
                "total_count": context["total_count"], "sample_complete": context["sample_complete"],
                "catalog_sha256": context["catalog_sha256"]}
        if versioned:
            result["knowledge_hints"] = context["optional_knowledge"]
        return result
