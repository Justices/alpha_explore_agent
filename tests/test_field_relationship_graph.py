"""Graph provenance, hypothesis connectivity and recovery."""
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.relationship_graph import (
    validate_graph,
    validate_hypothesis_graph,
)
from tests.postgresql_instance import checkpoint_evidence
from tests.profile_case import ProfileCase


def edge(left, right):
    return {"from_field": left, "to_field": right, "relationship_type": "temporal_revision",
            "economic_relation": "Compare current and prior forecast observations",
            "unit_alignment": "compatible", "time_alignment": "unknown",
            "source_excerpts": {left: "Earnings forecast " + left[1:],
                                right: "Earnings forecast " + right[1:]},
            "uncertainties": ["Forecast horizons require confirmation"]}


class RelationshipGraphTests(ProfileCase):
    def test_graph_bound_to_semantics_and_hypothesis(self):
        profile = self.profile()
        proposed = {"edges": [edge("f0", "f1"), edge("f1", "f2")],
                    "unresolved": ["Other relationship families not tested"]}
        graph = validate_graph(proposed, profile)
        refs = [row["edge_id"] for row in graph["edges"]]
        hypothesis = {"anchor_field": "f0", "field_ids": ["f0", "f1", "f2"],
                      "graph_edge_ids": refs}
        validate_hypothesis_graph({"relationships": [hypothesis]}, graph)
        with self.assertRaises(ResearchError):
            validate_hypothesis_graph({"relationships": [{**hypothesis, "graph_edge_ids": refs[:1]}]}, graph)
        with self.assertRaises(ResearchError):
            validate_hypothesis_graph({"relationships": [{**hypothesis, "field_ids": ["f0"]}]}, graph)

    def test_graph_reuses_exact_semantic_snapshot_with_origin(self):
        profile=self.profile()
        graph=validate_graph({"edges":[edge("f0","f1")],"unresolved":["bounded"]},profile)
        saved=checkpoint_evidence(profile=profile, graph=graph, origin="original-call")
        self.assertEqual(validate_graph(saved["graph"], saved["profile"],assigned_ids=True),graph)
        saved["profile"]["fields"][0]["description_excerpt"]="changed"
        with self.assertRaises(ResearchError):validate_graph(saved["graph"],saved["profile"],assigned_ids=True)

    def test_fake_field_quote_duplicate_and_unknown_alignment_rejected(self):
        profile = self.profile()
        bad = edge("f0", "f1")
        bad["source_excerpts"]["f0"] = "Earnings forecast 2"
        for edges in ([bad], [edge("f0", "f8")],
                      [edge("f0", "f1"), edge("f1", "f0")],
                      [{**edge("f0", "f1"), "uncertainties": []}]):
            with self.assertRaises(ResearchError):
                validate_graph({"edges": edges, "unresolved": ["bounded"]}, profile)

    def test_single_field_allowed_without_inventing_relationship(self):
        graph = {"edges": []}
        validate_hypothesis_graph({"relationships": [{"anchor_field": "f0",
            "field_ids": ["f0"], "graph_edge_ids": []}]}, graph)


