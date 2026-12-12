"""Pure AST inventory and economic review validation shared by research workflows."""
from alpha_research.expressions.validator import Parser, walk

ASSESSMENTS = ("informative", "necessary_control", "redundant", "unsupported")
VERDICTS = ("PASS", "REVISE", "REJECT")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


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


def validate_review(row, request):
    if (not isinstance(row, dict) or row.get("expression") != request["expression"]
            or row.get("verdict") not in VERDICTS or not _text(row.get("reason"))
            or type(row.get("hypothesis_consistent")) is not bool
            or type(row.get("material_risk_unresolved")) is not bool):
        raise ValueError("economic review is not bound to the exact expression")
    risks = row.get("risks")
    if not isinstance(risks, list) or any(not _text(v) for v in risks):
        raise ValueError("economic review risk evidence is missing")
    actual = row.get("components")
    expected = request["components"]
    if not isinstance(actual, list) or len(actual) != len(expected):
        raise ValueError("review must cover every actual AST component")
    for item, component in zip(actual, expected):
        if (not isinstance(item, dict)
                or item.get("component_id") != component["component_id"]
                or item.get("operator") != component["operator"]
                or item.get("assessment") not in ASSESSMENTS
                or not _text(item.get("contribution"))):
            raise ValueError("economic review has an invalid AST component assessment")
    if row["verdict"] == "PASS" and (
            not row["hypothesis_consistent"] or row["material_risk_unresolved"]
            or any(item["assessment"] not in ("informative", "necessary_control") for item in actual)):
        raise ValueError("economic review PASS contradicts its component or risk findings")
    return row


