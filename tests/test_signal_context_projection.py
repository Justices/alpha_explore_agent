import copy
import json
import unittest

from alpha_research.workflows.regular.signal_context import project_signal_request


class SignalContextProjectionTests(unittest.TestCase):
    def test_repair_keeps_only_bound_evidence_and_exact_dedup_state(self):
        request = {
            "target_field_ids": ["a", "b"],
            "signal_hypotheses": [
                {"anchor_field": "a", "field_ids": ["a", "c"], "graph_edge_ids": ["e1"]},
                {"anchor_field": "b", "field_ids": ["b", "d"], "graph_edge_ids": ["e2"]}],
            "fields": [{"id": f, "description": f * 100} for f in "abcd"],
            "vector_field_ids": ["c", "d"],
            "semantic_evidence": {"dataset": {"description": "dataset"}, "fields": [
                {"field_id": f, "interpretation": f * 200} for f in "abcd"]},
            "relationship_graph_evidence": {"edges": [{"edge_id": "e1"}, {"edge_id": "e2"}]},
            "observed_simulation_feedback": [{"mechanism": "other family"}],
            "operator_catalog": [{"name": "rank"}],
        }
        original = copy.deepcopy(request)
        seen = {"rank(a)", "rank(b)", "rank(c)", "rank(d)", "rank(b)+rank(c)"}
        current = project_signal_request(request, ["a"], seen)
        self.assertEqual([row["id"] for row in current["fields"]], ["a", "c"])
        self.assertEqual(current["vector_field_ids"], ["c"])
        self.assertEqual([row["field_id"] for row in current["semantic_evidence"]["fields"]], ["a", "c"])
        self.assertEqual(current["relationship_graph_evidence"]["edges"], [{"edge_id": "e1"}])
        self.assertEqual(set(current["prior_expressions"]), {"rank(a)", "rank(c)", "rank(b)+rank(c)"})
        self.assertEqual(current["prior_expression_omitted_count"], 2)
        self.assertEqual(current["observed_simulation_feedback"], original["observed_simulation_feedback"])
        self.assertEqual(current["operator_catalog"], original["operator_catalog"])
        self.assertEqual(request, original)
        self.assertEqual(len(seen), 5)
        self.assertLess(len(json.dumps(current)), len(json.dumps(original)))
