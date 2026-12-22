from collections import Counter

COUNTS = (
    "target_fields", "selected_anchors", "unselected_anchors", "processed_unselected_fields",
    "admitted_families", "rejected_families", "pending_selected_families",
    "admitted_expressions", "published_expressions", "published_groups",
    "qualified_groups", "readback_alpha_count", "execution_failure_count",
    "pending_groups", "pending_qualification_groups",
)

FAILURE_KINDS = frozenset({
    "economic_review_rejected", "review_revision_exhausted", "review_evidence_invalid",
    "static_rejected", "model_reported_unresolved", "construction_incomplete",
})

def compact_funnel(value):
    """Accept only the bounded numeric projection; no model text or inferred economics."""
    if (not isinstance(value, dict) or value.get("schema_version") != 1
            or value.get("advisory_only") is not True
            or value.get("economic_effectiveness_proven") is not False
            or type(value.get("generation_complete")) is not bool):
        return None
    counts = {key: value.get(key) for key in COUNTS}
    if any(type(n) is not int or n < 0 for n in counts.values()):
        return None
    failures = value.get("failure_counts")
    if (not isinstance(failures, dict) or set(failures) - FAILURE_KINDS
            or any(type(n) is not int or n < 0 for n in failures.values())
            or sum(failures.values()) != counts["rejected_families"]
            or counts["target_fields"] != counts["selected_anchors"] + counts["unselected_anchors"]
            or counts["selected_anchors"] != counts["admitted_families"] + counts["rejected_families"] + counts["pending_selected_families"]
            or counts["processed_unselected_fields"] > counts["unselected_anchors"]
            or counts["published_expressions"] > counts["admitted_expressions"]
            or counts["qualified_groups"] > counts["published_groups"]):
        return None
    return {"schema_version": 1, "advisory_only": True, **counts,
            "generation_complete": value["generation_complete"],
            "failure_counts": dict(failures), "economic_effectiveness_proven": False}

def scope_funnel(result, item):
    scope = result.get("scope") if isinstance(result, dict) else None
    if (not isinstance(scope, dict) or result.get("dataset_id") != item.get("dataset_id")
            or any(key not in scope or key not in item or scope[key] != item[key]
                   for key in ("region", "delay", "universe"))):
        return None
    return compact_funnel(result.get("research_funnel"))

def generation_outcome(result, funnel):
    if funnel is None:
        return "evidence_unavailable"
    if result.get("budget_exhausted") is True:
        return "budget_limited"
    if result.get("generation_failure_code") == "GENERATION_REJECTED":
        return "generation_rejected"
    if result.get("field_research_status") == "no_signal_hypothesis":
        return "no_selected_hypothesis"
    if result.get("pending_groups") or result.get("pending_qualification_groups"):
        return "execution_or_qualification_pending"
    if not funnel["generation_complete"]:
        return "generation_incomplete"
    return "admitted_families" if funnel["admitted_families"] else "generation_unresolved"

def recent_anchors(result, funnel):
    """Only previously selected anchor IDs, never an inference about untested fields."""
    if not funnel or not funnel["generation_complete"]:
        return {}
    fields = result["research_funnel"].get("fields")
    if not isinstance(fields, list) or len(fields) != funnel["target_fields"]:
        return {}
    selected = [row.get("field_id") for row in fields
                if isinstance(row, dict) and row.get("hypothesis_id")]
    if (len(selected) != funnel["selected_anchors"]
            or any(not isinstance(name, str) or not name for name in selected)
            or len(set(selected)) != len(selected)):
        return {}
    return {"previous_anchor_fields": selected}

def dataset_funnels(attempts):
    """Aggregate all recorded attempts before filtering or paging the individual rows."""
    groups = {}
    for row in attempts:
        if not isinstance(row, dict) or not isinstance(row.get("dataset_id"), str):
            continue
        funnel = compact_funnel(row.get("research_funnel"))
        if not funnel:
            continue
        counts = groups.setdefault(row["dataset_id"], Counter())
        counts.update({key: funnel[key] for key in (
            "target_fields", "selected_anchors", "unselected_anchors", "admitted_families",
            "rejected_families", "published_expressions", "readback_alpha_count")})
    return [{"dataset_id": name, **counts} for name, counts in sorted(groups.items())]
