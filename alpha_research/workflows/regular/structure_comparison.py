import math

from collections import Counter

def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)

def compare_structures(variants, observations):
    comparisons, stages, shapes = [], Counter(), Counter()
    for variant in variants:
        design = variant.get("comparison") or {}
        if not design:
            continue
        stages[design["stage"]] += 1
        if design.get("structure_fingerprint"):
            shapes[design["structure_fingerprint"]] += 1
        parent = design.get("parent_expression")
        for stage in design.get("unresolved_stages", []):
            comparisons.append({"relationship_id": design.get("relationship_id"),
                "stage": stage, "status": "pending", "metric_deltas": {},
                "parent_expression": variant["expression"], "expression": None,
                "reason": "structure generation remains unresolved"})
        if not parent:
            continue
        observed, reference = observations.get(variant["expression"]), observations.get(parent)
        before = (reference or {}).get("metrics") or {}
        after = (observed or {}).get("metrics") or {}
        deltas = {key: value - before[key] for key, value in after.items()
                  if _finite(value) and _finite(before.get(key))}
        comparisons.append({
            **design, "expression": variant["expression"],
            "status": "measured" if observed and reference and deltas else "pending",
            "metric_deltas": deltas,
            "missing_metrics": sorted((set(before) | set(after)) - set(deltas)),
            "reference": reference, "observed": observed,
        })
    return {"schema_version": 1, "stage_counts": dict(stages),
            "structure_counts": dict(shapes), "comparisons": comparisons,
            "out_of_sample": "unverified", "effectiveness_proven": False,
            "interpretation": "In-sample observations only; compare gates, costs, period stability and correlations before retaining a component."}

def comparison_feedback(report):
    """Keep next-round context compact without converting missing controls to success."""
    if not isinstance(report, dict):
        return None
    return {"effectiveness_proven": False, "out_of_sample": "unverified",
            "stage_counts": report.get("stage_counts", {}),
            "comparisons": [{k: row.get(k) for k in (
                "relationship_id", "stage", "expression", "parent_expression", "status", "metric_deltas")}
                for row in report.get("comparisons", [])]}
