"""Independent, evidence-bound pre-Simulation review of exact signal variants."""
import copy

from alpha_research.domain.signal_variants import MAX_REVIEW_VARIANTS
from alpha_research.expressions.economic_review import component_inventory, validate_review as _validate_review
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.semantic_evidence import _text
from alpha_research.workflows.regular.field_diagnostics import project_field_diagnostics

REVIEW_CONTRACT = "signal_economic_review_v1"
def review_input(variant, context):
    research = {k: v for k, v in variant["research"].items() if k != "signal_review"}
    return {"dataset_id": context.dataset_id, "scope": context.scope,
            "research_type": context.research_type, "field_id": variant["field_id"],
            "expression": variant["expression"], "comparison": variant["comparison"],
            "reason": variant["reason"], "research": research,
            "components": component_inventory(variant["expression"]),
            **project_field_diagnostics(context, set(research.get("relationship_evidence", {}).get("field_ids", [variant["field_id"]])))}


def validate_review(row, request):
    try:
        return _validate_review(row, request)
    except ValueError as exc:
        raise ResearchError(str(exc)) from exc


def verify_saved_review(saved, expected, context):
    """Revalidate a sealed review against the reconstructed variant on recovery."""
    review = saved.get("research", {}).get("signal_review")
    request = review_input(expected, context)
    if (not isinstance(review, dict) or review.get("contract") != REVIEW_CONTRACT
            or review.get("input_sha256") != fingerprint_json(request)
            or not _text(review.get("model_call_id"))
            or not _text(review.get("model_session_id"))):
        raise ResearchError("signal review evidence is missing or changed")
    decision = validate_review(review.get("decision"), request)
    if decision["verdict"] != "PASS":
        raise ResearchError("nonpassing economic review cannot enter simulation")
    expected["research"]["signal_review"] = copy.deepcopy(review)


def review_families(decisions, identity, context, families, *, stopped=lambda: False):
    """Bound review output per call without splitting an atomic signal family."""
    passed, rejected, packet = {}, {}, {}
    count = 0
    for field, family in families.items():
        if len(family) > MAX_REVIEW_VARIANTS:
            raise ResearchError("signal family exceeds the review packet limit")
        if packet and count + len(family) > MAX_REVIEW_VARIANTS:
            accepted, failures = _review_packet(decisions, identity, context, packet, stopped=stopped)
            passed.update(accepted)
            rejected.update(failures)
            packet, count = {}, 0
        packet[field] = family
        count += len(family)
    if packet:
        accepted, failures = _review_packet(decisions, identity, context, packet, stopped=stopped)
        passed.update(accepted)
        rejected.update(failures)
    return passed, rejected


def _review_packet(decisions, identity, context, families, *, stopped):
    """No member of a failed family passes."""
    if not families:
        return {}, {}
    if stopped():
        raise ResearchError("stopped before economic signal review")
    requests = [review_input(variant, context) for family in families.values() for variant in family]
    diversity = {}
    if any("signal_count" in row["comparison"] for row in requests):
        diversity["structural_review"] = (
            "For each standalone implementation, check its distinct economic contribution against "
            "the other signals with the same relationship_id. Require a separate verdict and actual "
            "component evidence for EVERY expression. Do not pass cosmetic rewrites, parameter-only "
            "changes, or equivalent transformations. They are parallel experiments, not a baseline "
            "and its controls."
        )
    result = decisions.decide("review_signal_expressions", {
        "dataset_id": context.dataset_id, "scope": context.scope,
        "review_contract": REVIEW_CONTRACT, "variants": requests,
        "target_field_ids": list(families), **diversity,
    }, identity=identity)
    response = result.decision
    rows = response.get("reviews") if isinstance(response, dict) else None
    expected = {request["expression"]: request for request in requests}
    by_expr = {}
    valid_set = isinstance(rows, list)
    if valid_set:
        for row in rows:
            expression = row.get("expression") if isinstance(row, dict) else None
            if (not isinstance(expression, str) or expression not in expected
                    or expression in by_expr):
                valid_set = False
                break
            by_expr[expression] = row
    valid_set = valid_set and set(by_expr) == set(expected)
    passed, rejected = {}, {}
    for field, family in families.items():
        reviews, problems, terminal = [], [], False
        for item in family:
            expression = item["expression"]
            try:
                if not valid_set:
                    raise ResearchError("review response does not cover the exact packet")
                row = validate_review(by_expr[expression], expected[expression])
            except ResearchError as exc:
                problems.append({"expression": expression, "reason": str(exc)})
                continue
            if row["verdict"] != "PASS":
                terminal = terminal or row["verdict"] == "REJECT"
                problems.append({"expression": expression, "reason": row["reason"],
                                 "verdict": row["verdict"], "components": row["components"],
                                 "risks": row["risks"]})
                continue
            reviews.append({"contract": REVIEW_CONTRACT,
                            "input_sha256": fingerprint_json(expected[expression]),
                            "model_call_id": result.call_id,
                            "model_session_id": result.identity.session_id,
                            "decision": row})
        if problems:
            rejected[field] = {"field_id": field, "reason": "independent economic review did not pass",
                               "review_verdict": "REJECT" if terminal else "REVISE",
                               "review_feedback": problems, "model_call_id": result.call_id}
            continue
        for item, review in zip(family, reviews):
            item["research"]["signal_review"] = review
        passed[field] = family
    return passed, rejected
