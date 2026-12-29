"""Independent bounded semantic discovery; model output is a proposal only.

The caller injects a recorded decision port. This module neither constructs
a provider nor acquires execution resources. No data taxonomy is required
by research direction discovery.
"""
from typing import Protocol
from alpha_research.knowledge.intelligence_contracts import text_value
from alpha_research.state.fingerprint import fingerprint_json, canonical_json_bytes


class CognitionDecisionPort(Protocol):
    def decide(self, task: str, context: dict) -> dict: ...


def sample_context(partition, *, maximum=100, member_ids=None):
    if type(maximum) is not int or not 1 <= maximum <= 100:
        raise ValueError("invalid cognition sample size")
    rows = sorted(partition["rows"], key=lambda row: row["id"])
    # Spread the sample across the sorted catalog rather than take its first family.
    count = min(maximum, len(rows))
    if member_ids is None:
        selected = [rows[i * len(rows) // count] for i in range(count)] if count else []
    else:
        index = {row["id"]: row for row in rows}
        if (len(index) != len(rows) or not isinstance(member_ids, list)
                or len(member_ids) != count or len(set(member_ids)) != count
                or any(member not in index for member in member_ids)):
            raise ValueError("frozen rule sample differs from catalog")
        selected = [index[member] for member in member_ids]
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
    if context["kind"] == "dataset_scope_catalog":
        context["target"] = "scope"
        context["classification_unit"] = "Dataset"
        context["classification_constraints"] = (
            "Classify entire Datasets by economic object, source, information type or timing. "
            "Use only id, name or description rules. Never infer a field_family or measured results.")
    if len(canonical_json_bytes(context)) > 60000:
        raise ValueError("cognition sample exceeds evidence budget; choose a smaller sample")
    if partition.get("cognition_schema_version") in (2, 3):
        hints = partition.get("knowledge_hints", {"status": "NOT_FOUND", "items": []})
        enriched = {**context, "optional_knowledge": hints}
        context = enriched if len(canonical_json_bytes(enriched)) <= 60000 else {
            **context, "optional_knowledge": {"status": "PARTIAL", "items": [], "reason": "CONTEXT_BYTE_LIMIT"}}
        if len(canonical_json_bytes(context)) > 60000:
            raise ValueError("cognition sample exceeds evidence budget; choose a smaller sample")
    return context


def discovery_result(decisions, task, context):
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


def evidence_limitations(values):
    if not isinstance(values, list) or len(values) > 32:
        raise ValueError("invalid cognition limitations")
    for item in values:
        text_value(item, 2000)
    return values
