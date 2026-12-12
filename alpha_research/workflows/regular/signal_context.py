"""Deterministic packet projection. Frozen evidence and full dedup state stay local."""
from alpha_research.expressions.validator import Parser, walk


def _overlap(expression, fields):
    try:
        return any(node.kind == "ident" and node.value in fields
                   for node, _ in walk(Parser(expression).parse()))
    except (ValueError, TypeError):
        return True  # Keep unreadable prior evidence rather than silently omit it.


def project_signal_request(request, targets, seen):
    targets = list(targets)
    hypotheses = [row for row in request["signal_hypotheses"] if row["anchor_field"] in targets]
    fields = {field for row in hypotheses for field in row["field_ids"]}
    current = {**request, "target_field_ids": targets, "signal_hypotheses": hypotheses}
    if "fields" in request:
        current["fields"] = [row for row in request["fields"] if row["id"] in fields]
    if "vector_field_ids" in request:
        current["vector_field_ids"] = [field for field in request["vector_field_ids"] if field in fields]
    if "semantic_evidence" in request:
        source = request["semantic_evidence"]
        current["semantic_evidence"] = {**source, "fields": [
            row for row in source["fields"] if row["field_id"] in fields]}
    if "relationship_graph_evidence" in request:
        source = request["relationship_graph_evidence"]
        edge_ids = {edge for row in hypotheses for edge in row.get("graph_edge_ids", [])}
        current["relationship_graph_evidence"] = {**source, "edges": [
            edge for edge in source["edges"] if edge["edge_id"] in edge_ids]}
    prior = sorted(seen)
    current["prior_expressions"] = [expr for expr in prior if _overlap(expr, fields)]
    current["prior_expression_count"] = len(prior)
    current["prior_expression_omitted_count"] = len(prior) - len(current["prior_expressions"])
    # Preserve the bounded cross-family feedback: failures in other mechanisms
    # may still be useful and are not necessarily unrelated to this hypothesis.
    return current
