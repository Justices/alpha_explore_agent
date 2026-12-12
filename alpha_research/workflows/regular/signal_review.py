"""Independent, evidence-bound pre-Simulation review of exact signal variants."""
import copy

from alpha_research.expressions.validator import Parser, walk
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.semantic_evidence import _text

REVIEW_CONTRACT = "signal_economic_review_v1"
ASSESSMENTS = ("informative", "necessary_control", "redundant", "unsupported")
VERDICTS = ("PASS", "REVISE", "REJECT")


def component_inventory(expression):
    """Enumerate actual AST operator instances, not merely distinct names."""
    components = []
    for node, _ in walk(Parser(expression).parse()):
        if node.kind in ("call", "binary", "ternary") or (
                node.kind == "unary" and node.children[0].kind != "num"):
            components.append({"component_id": f"c{len(components) + 1}",
                               "kind": node.kind,
                               "operator": "?:" if node.kind == "ternary" else node.value})
    return components


def review_input(variant, context):
    research = {k: v for k, v in variant["research"].items() if k != "signal_review"}
    return {"dataset_id": context.dataset_id, "scope": context.scope,
            "research_type": context.research_type, "field_id": variant["field_id"],
            "expression": variant["expression"], "comparison": variant["comparison"],
            "reason": variant["reason"], "research": research,
            "components": component_inventory(variant["expression"])}


def validate_review(row, request):
    if (not isinstance(row, dict) or row.get("expression") != request["expression"]
            or row.get("verdict") not in VERDICTS or not _text(row.get("reason"))
            or type(row.get("hypothesis_consistent")) is not bool
            or type(row.get("material_risk_unresolved")) is not bool):
        raise ResearchError("economic review is not bound to the exact expression")
    risks = row.get("risks")
    if not isinstance(risks, list) or any(not _text(v) for v in risks):
        raise ResearchError("economic review risk evidence is missing")
    actual = row.get("components")
    expected = request["components"]
    if not isinstance(actual, list) or len(actual) != len(expected):
        raise ResearchError("review must cover every actual AST component")
    for item, component in zip(actual, expected):
        if (not isinstance(item, dict)
                or item.get("component_id") != component["component_id"]
                or item.get("operator") != component["operator"]
                or item.get("assessment") not in ASSESSMENTS
                or not _text(item.get("contribution"))):
            raise ResearchError("economic review has an invalid AST component assessment")
    if row["verdict"] == "PASS" and (
            not row["hypothesis_consistent"] or row["material_risk_unresolved"]
            or any(item["assessment"] not in ("informative", "necessary_control") for item in actual)):
        raise ResearchError("economic review PASS contradicts its component or risk findings")
    return row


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
    """One bounded review call per packet; no member of a failed family passes."""
    if not families:
        return {}, {}
    if stopped():
        raise ResearchError("stopped before economic signal review")
    requests = [review_input(variant, context) for family in families.values() for variant in family]
    result = decisions.decide("review_signal_expressions", {
        "dataset_id": context.dataset_id, "scope": context.scope,
        "review_contract": REVIEW_CONTRACT, "variants": requests,
        "target_field_ids": list(families),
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
