"""Graph provenance, hypothesis connectivity and recovery."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from types import SimpleNamespace

from tests.test_semantic_analysis import context, decision
from alpha_research.state.store import read_json, atomic_write_json
from alpha_research.workflows.regular.semantic_analysis import prepare_semantics
from alpha_research.workflows.regular.relationship_graph import (
    prepare_graph, validate_graph, validate_hypothesis_graph, load_graph,
)
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired


def edge(left, right):
    return {"from_field": left, "to_field": right, "relationship_type": "temporal_revision",
            "economic_relation": "Compare current and prior forecast observations",
            "unit_alignment": "compatible", "time_alignment": "unknown",
            "source_excerpts": {left: "Earnings forecast " + left[1:],
                                right: "Earnings forecast " + right[1:]},
            "uncertainties": ["Forecast horizons require confirmation"]}


class RelationshipGraphTests(unittest.TestCase):
    def test_graph_bound_to_semantics_and_hypothesis(self):
        with tempfile.TemporaryDirectory() as root:
            batch = context(Path(root) / "a", count=3)
            model = Mock()
            model.decide.side_effect = decision
            profile, sha = prepare_semantics(batch, model, None)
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
            model.decide.side_effect = None
            model.decide.return_value = SimpleNamespace(decision=proposed, call_id="graph-call",
                                                         identity=SimpleNamespace(session_id="test-session"))
            result, digest = prepare_graph(batch, model, None, profile, sha)
            self.assertEqual(result, graph)
            self.assertEqual(load_graph(batch, profile, sha, digest), (graph, digest))
            model.reset_mock()
            self.assertEqual(prepare_graph(batch, model, None, profile, sha), (graph, digest))
            model.decide.assert_not_called()
            path = batch.batch_dir / "field_relationship_graph.json"
            record = read_json(path)
            record["graph"]["edges"][0]["source_excerpts"]["f0"] = "fabricated"
            atomic_write_json(path, record)
            with self.assertRaises(BatchRecoveryRequired):
                load_graph(batch, profile, sha)

    def test_graph_reuses_exact_semantic_snapshot_with_origin(self):
        with tempfile.TemporaryDirectory() as root:
            first = context(Path(root) / "a", count=3)
            second = context(Path(root) / "b", count=3)
            model = Mock()
            model.decide.side_effect = decision
            profile, sha = prepare_semantics(first, model, None)
            self.assertEqual(prepare_semantics(second, model, None), (profile, sha))
            model.decide.side_effect = None
            model.decide.return_value = SimpleNamespace(
                decision={"edges": [edge("f0", "f1")], "unresolved": ["bounded"]},
                call_id="original-call", identity=SimpleNamespace(session_id="original-session"))
            graph, _ = prepare_graph(first, model, None, profile, sha)
            model.reset_mock()
            reused, digest = prepare_graph(second, model, None, profile, sha)
            self.assertEqual(reused, graph)
            model.decide.assert_not_called()
            self.assertEqual(load_graph(second, profile, sha, digest), (graph, digest))
            record = read_json(second.batch_dir / "field_relationship_graph.json")
            self.assertEqual(record["origin"]["research_id"], first.research_id)
            self.assertEqual(record["model_call_id"], "original-call")
            record["origin"]["record_sha256"] = "wrong"
            atomic_write_json(second.batch_dir / "field_relationship_graph.json", record)
            with self.assertRaises(BatchRecoveryRequired):
                load_graph(second, profile, sha)

    def test_fake_field_quote_duplicate_and_unknown_alignment_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            batch = context(Path(root) / "a", count=3)
            model = Mock()
            model.decide.side_effect = decision
            profile, _ = prepare_semantics(batch, model, None)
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


if __name__ == "__main__":
    unittest.main()
