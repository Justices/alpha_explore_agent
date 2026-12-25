def native_review_fixture(context):
    """Explicit synthetic verdict for offline tests only."""
    return {
        "reviews": [{**{k: part[k] for k in ("part", "expression")},
                     "verdict": "PASS", "reason": "offline fixture",
                     "hypothesis_consistent": True, "material_risk_unresolved": False, "risks": [],
                     "components": [{**{k: c[k] for k in ("component_id", "operator")},
                                     "assessment": "informative", "contribution": "offline fixture"}
                                    for c in part["components"]]} for part in context["parts"]],
        "overall_verdict": "PASS", "overall_reason": "offline fixture",
        "overall_hypothesis_consistent": True, "overall_material_risk_unresolved": False,
        "overall_risks": [],
    }
