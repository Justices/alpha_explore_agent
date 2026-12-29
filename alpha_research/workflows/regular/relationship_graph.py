import copy

from alpha_research.state.fingerprint import fingerprint_json

from alpha_research.workflows.regular.errors import ResearchError

from alpha_research.workflows.regular.semantic_evidence import semantic_text

GRAPH_CONTRACT = "field_relationship_graph_v1"

MAX_EDGES = 32

RELATION_TYPES = (
    "same_measure", "temporal_revision", "term_structure", "expectation_realization",
    "dispersion", "scale_normalization", "component_total", "relative_value",
    "information_breadth", "risk_conditioning", "complementary_information",
)

ALIGNMENT = ("compatible", "requires_normalization", "unknown", "incompatible")

def _edge_id(left, right, kind):
    return "rel-" + fingerprint_json([left, right, kind])[:24]

def validate_graph(proposed, profile, *, assigned_ids=False):
    if not isinstance(proposed, dict) or not isinstance(proposed.get("edges"), list):
        raise ResearchError("field relationship graph needs an edges list")
    unresolved = proposed.get("unresolved")
    if (not isinstance(unresolved, list) or any(not semantic_text(row) for row in unresolved)
            or not unresolved or len(proposed["edges"]) > MAX_EDGES):
        raise ResearchError("relationship graph needs explicit coverage limitations and bounded edges")
    fields = {row["field_id"]: row for row in profile["fields"]}
    edges, seen = [], set()
    for row in proposed["edges"]:
        if not isinstance(row, dict):
            raise ResearchError("field relationship edge is unreadable")
        left, right, kind = row.get("from_field"), row.get("to_field"), row.get("relationship_type")
        if (not isinstance(left, str) or not isinstance(right, str) or left == right
                or left not in fields or right not in fields or kind not in RELATION_TYPES
                or row.get("unit_alignment") not in ALIGNMENT or row.get("time_alignment") not in ALIGNMENT
                or not semantic_text(row.get("economic_relation"))):
            raise ResearchError("relationship endpoints, type or alignment are invalid")
        quotes = row.get("source_excerpts")
        uncertainties = row.get("uncertainties")
        if (not isinstance(quotes, dict) or set(quotes) != {left, right}
                or any(quotes[field] != fields[field]["description_excerpt"] for field in quotes)
                or not isinstance(uncertainties, list) or any(not semantic_text(v) for v in uncertainties)):
            raise ResearchError("relationship edge lacks exact semantic source evidence")
        if (("unknown" in (row["unit_alignment"], row["time_alignment"])
                or any(value is None for value in quotes.values())) and not uncertainties):
            raise ResearchError("unknown relationship alignment needs an unresolved question")
        key = (tuple(sorted((left, right))), kind)
        edge_id = _edge_id(left, right, kind)
        if key in seen or (assigned_ids and row.get("edge_id") != edge_id):
            raise ResearchError("relationship edge identity is duplicate or inconsistent")
        seen.add(key)
        edges.append({**row, "edge_id": edge_id})
    return {"contract": GRAPH_CONTRACT, "nodes": list(fields), "edges": edges,
            "unresolved": list(unresolved)}

def validate_hypothesis_graph(plan, graph):
    """Every multi-field hypothesis must cite a connected, usable subgraph."""
    edges = {row["edge_id"]: row for row in graph["edges"]}
    for hypothesis in plan["relationships"]:
        fields = set(hypothesis["field_ids"])
        refs = hypothesis.get("graph_edge_ids")
        if (not isinstance(refs, list) or any(not isinstance(ref, str) or ref not in edges for ref in refs)
                or len(refs) != len(set(refs))):
            raise ResearchError("hypothesis relationship graph references are invalid")
        if len(fields) == 1:
            if refs:
                raise ResearchError("single-field hypothesis cannot cite unrelated graph edges")
            continue
        reached = {hypothesis["anchor_field"]}
        for ref in refs:
            edge = edges[ref]
            if ({edge["from_field"], edge["to_field"]} - fields
                    or "incompatible" in (edge["unit_alignment"], edge["time_alignment"])):
                raise ResearchError("hypothesis cites an outside or incompatible field relationship")
        for _ in range(len(fields)):
            for ref in refs:
                edge = edges[ref]
                pair = {edge["from_field"], edge["to_field"]}
                if reached & pair:
                    reached.update(pair)
        if reached != fields:
            raise ResearchError("hypothesis fields are not connected by cited economic relationships")

def select_graph_evidence(plan, hypotheses, fields):
    graph = plan.get("relationship_graph")
    if graph is None:
        return None
    refs = {ref for hypothesis in hypotheses for ref in hypothesis["graph_edge_ids"]}
    fields = set(fields)
    return copy.deepcopy({
        "contract": GRAPH_CONTRACT,
        "edges": [edge for edge in graph["edges"] if edge["edge_id"] in refs
                  and {edge["from_field"], edge["to_field"]} <= fields],
    })
