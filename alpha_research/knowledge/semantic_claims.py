"""Validate semantic profiles without treating model hypotheses as observations."""
from alpha_research.knowledge.intelligence_contracts import text_value

PROFILE_AXES = frozenset({"economic_domain", "generation_mechanism", "information_characteristics",
                          "time_basis", "unit_basis", "quality_risks", "research_opportunities"})
RELATIONS = frozenset({"COMPLEMENTS", "DERIVED_FROM", "REDUNDANT_WITH", "LEADS", "LAGS"})


def semantic_profile(value, member_ids):
    if not isinstance(value, dict) or set(value) != {"claims", "relations"}:
        raise ValueError("invalid semantic profile shape")
    claims, relations = value["claims"], value["relations"]
    if not isinstance(claims, list) or len(claims) > 24 or not isinstance(relations, list) or len(relations) > 24:
        raise ValueError("semantic claim limit exceeded")
    checked, edges = [], []
    for row in claims:
        if not isinstance(row, dict) or set(row) != {"axis", "statement", "support_member_ids", "limitations"}:
            raise ValueError("invalid semantic claim")
        if row["axis"] not in PROFILE_AXES:
            raise ValueError("invalid semantic axis")
        text_value(row["statement"], 1200)
        support = row["support_member_ids"]
        if (not isinstance(support, list) or not 1 <= len(support) <= 12
                or any(not isinstance(x, str) or x not in member_ids for x in support)):
            raise ValueError("semantic claim requires supplied member evidence")
        text_value(row["limitations"], 1000)
        checked.append({**row, "evidence_kind": "SEMANTIC_INFERRED", "status": "PROPOSED"})
    seen = set()
    for row in relations:
        if not isinstance(row, dict) or set(row) != {"source", "target", "type", "mechanism", "limitations", "verification_question"}:
            raise ValueError("invalid relationship proposal")
        source, target = row["source"], row["target"]
        if (not isinstance(source, str) or not isinstance(target, str) or source not in member_ids
                or target not in member_ids or source == target or row["type"] not in RELATIONS):
            raise ValueError("relationship must link distinct supplied members")
        identity = (source, target, row["type"])
        if identity in seen:
            raise ValueError("duplicate relationship proposal")
        seen.add(identity)
        for name in ("mechanism", "limitations", "verification_question"):
            text_value(row[name], 1200)
        edges.append({**row, "evidence_kind": "SEMANTIC_INFERRED", "status": "PROPOSED"})
    return {"claims": checked, "relations": edges, "observations_status": "UNKNOWN"}
