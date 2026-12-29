"""Discover bounded conceptual methods and signal patterns from frozen facts.

These assets are advisory and cannot be executed as expressions or used as
qualification evidence. Publication is owned by the research cognition use case.
"""
from alpha_research.knowledge.cognition_discovery import discovery_result, evidence_limitations, sample_context
from alpha_research.knowledge.intelligence_contracts import text_value
from alpha_research.state.fingerprint import canonical_json_bytes


class ResearchPatternDiscovery:
    def __init__(self, decisions):
        self.decisions = decisions

    def discover(self, partition, directions, *, maximum=100):
        if partition.get("cognition_schema_version") != 3 or partition["evidence"]["kind"] != "field_catalog":
            raise ValueError("research patterns require frozen v3 field evidence")
        sample = sample_context(partition, maximum=maximum)
        field_ids = {row["id"] for row in sample["members"]}
        direction_ids = {row["id"] for row in directions[:16]}
        context = {**sample, "directions": [{"id": row["id"],
            "mechanism": row["mechanism"][:300], "hypothesis": row["hypothesis"][:300]}
            for row in directions[:16]]}
        if len(canonical_json_bytes(context)) > 60000:
            raise ValueError("research pattern context exceeds evidence budget")
        decision, lineage = discovery_result(self.decisions, "discover_research_patterns_v1", context)
        if set(decision) != {"methods", "patterns", "limitations"}:
            raise ValueError("invalid research pattern decision")
        evidence_limitations(decision["limitations"])
        methods, patterns = decision["methods"], decision["patterns"]
        if (not isinstance(methods, list) or len(methods) > 16
                or not isinstance(patterns, list) or len(patterns) > 16):
            raise ValueError("research asset limit exceeded")
        checked_methods, checked_patterns = [], []
        for values, shape, output in (
                (methods, {"id", "name", "purpose", "preconditions", "limitations"}, checked_methods),
                (patterns, {"id", "name", "direction_id", "field_ids", "construction",
                            "expected_behavior", "falsification", "limitations"}, checked_patterns)):
            seen = set()
            for row in values:
                if not isinstance(row, dict) or set(row) != shape:
                    raise ValueError("invalid research asset shape")
                identifier = text_value(row["id"], 120)
                if identifier in seen:
                    raise ValueError("duplicate research asset")
                seen.add(identifier)
                for name in shape - {"id", "direction_id", "field_ids"}:
                    text_value(row[name], 1200)
                if output is checked_patterns:
                    if row["direction_id"] not in direction_ids:
                        raise ValueError("signal pattern refers to an unproposed direction")
                    selected = row["field_ids"]
                    if (not isinstance(selected, list) or not 1 <= len(selected) <= 8
                            or len(set(selected)) != len(selected) or any(field not in field_ids for field in selected)):
                        raise ValueError("signal pattern fields differ from supplied Dataset sample")
                output.append({**row, "status": "PROPOSED", "evidence_kind": "SEMANTIC_INFERRED",
                               "execution_status": "UNVERIFIED"})
        return {"methods": checked_methods, "patterns": checked_patterns,
                "limitations": decision["limitations"], "lineage": lineage,
                "sample_count": sample["sample_count"], "total_count": sample["total_count"],
                "sample_complete": sample["sample_complete"], "catalog_sha256": sample["catalog_sha256"]}
