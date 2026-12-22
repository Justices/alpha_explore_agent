def _semantic_facts(field_id, description):
    """Conservative human-readable clues; no automatic economic equivalence."""
    tokens = (field_id + " " + description).lower()
    if "ratio" in tokens:
        measure = "revision_ratio"
    elif "count" in tokens or field_id.endswith("_cnt"):
        measure = "revision_count"
    elif "score" in tokens:
        measure = "score"
    elif "flag" in tokens:
        measure = "flag"
    else:
        measure = "other_or_ambiguous"
    if "increase" in field_id or "upward" in tokens:
        direction = "upward_only"
    elif "decrease" in field_id or "downward" in tokens:
        direction = "downward_only"
    else:
        direction = "mixed_or_unspecified"
    horizons = tuple(h for h in ("q1", "q2", "q3", "q4")
                     if h in field_id.lower().split("_"))
    return {
        "catalog_measure_clue": measure,
        "directionality_clue": direction,
        "forecast_quarter_clues": list(horizons),
        "economic_semantic_equivalence_to_source": "UNVERIFIED",
        "requires_human_examination": True,
    }
