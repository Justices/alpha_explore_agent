"""Advisory research-funnel projection from already validated frozen evidence.

Counts field anchors, expression variants and groups separately. Never grants
admission, invents a reason for an unselected field, or treats a failed gate
as economic falsification. No new persistence or model request contract.
"""
from collections import Counter


def generation_failure_kind(row):
    if row.get("review_verdict") == "REJECT":
        return "economic_review_rejected"
    if row.get("review_verdict") == "REVISE":
        problems = row.get("review_feedback")
        if isinstance(problems, list) and any(isinstance(problem, dict) and problem.get("verdict") == "REVISE" for problem in problems):
            return "review_revision_exhausted"
        return "review_evidence_invalid"
    reason = row.get("reason", "")
    if isinstance(reason, str) and reason.startswith(("signal fields or operators rejected:",
                          "signal comparison must change structure")):
        return "static_rejected"
    if row.get("unresolved_reason"):
        return "model_reported_unresolved"
    return "construction_incomplete"


def project_research_funnel(plan, structure, result, *, published_count):
    targets = plan["target_field_ids"]
    hypotheses = {row["anchor_field"]: row for row in structure["relationships"]}
    variants = plan.get("variants", [])
    admitted = {row["field_id"] for row in variants}
    failures = {row["field_id"]: row for row in plan.get("field_failures", [])}
    skipped = {row["field_id"] for row in plan.get("field_skips", [])}
    reasons = Counter(generation_failure_kind(row) for row in failures.values())
    fields = []
    for field in targets:
        hypothesis = hypotheses.get(field)
        failure = failures.get(field)
        if failure is not None:
            state = generation_failure_kind(failure)
        elif field in admitted:
            state = "admitted_family"
        elif field in skipped:
            state = "no_selected_hypothesis"
        elif hypothesis is not None:
            state = "selected_pending"
        else:
            state = "unselected_pending"
        fields.append({"field_id": field, "state": state,
                       "hypothesis_id": hypothesis.get("id") if hypothesis else None,
                       **({"failure_reason": failure.get("reason"),
                           "model_reported_reason": failure.get("unresolved_reason")}
                          if failure is not None else {})})
    completed = result.get("child_batches", [])
    return {
        "schema_version": 1, "advisory_only": True,
        "target_fields": len(targets), "selected_anchors": len(hypotheses),
        "unselected_anchors": len(targets) - len(hypotheses),
        "anchor_selection_rate": len(hypotheses) / len(targets) if targets else None,
        "processed_unselected_fields": len(skipped),
        "admitted_families": len(admitted), "rejected_families": len(failures),
        "pending_selected_families": len(set(hypotheses) - admitted - set(failures)),
        "admitted_expressions": len(variants), "published_expressions": published_count,
        "published_groups": len(plan.get("groups", [])),
        "qualified_groups": len(completed),
        "readback_alpha_count": len(result.get("alpha_ids", [])),
        "execution_failure_count": len(result.get("execution_failures", [])),
        "pending_groups": len(result.get("pending_groups", [])),
        "pending_qualification_groups": len(result.get("pending_qualification_groups", [])),
        "generation_complete": plan.get("generation_complete") is True,
        "failure_counts": dict(reasons),
        "structure_unresolved": structure["unresolved"],
        "fields": fields, "economic_effectiveness_proven": False,
    }
