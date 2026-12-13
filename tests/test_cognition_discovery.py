"""Offline discovery contracts with recorded decision substitutes."""
import unittest

from alpha_research.knowledge.taxonomy_discovery import TaxonomyDiscovery
from alpha_research.knowledge.direction_discovery import ResearchDirectionDiscovery
from alpha_research.application.cognition_decisions import RecordedCognitionDecisions
from alpha_research.agents.decisions import DecisionResult


class CognitionDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.partition = {"rows": [{"id": "eps_revision"}, {"id": "eps_mean"}, {"id": "revenue_revision"}],
                          "snapshot_sha256": "a" * 64,
                          "scope": {"region": "USA", "delay": 1, "universe": "TOP3000"},
                          "evidence": {"kind": "field_catalog", "dataset_id": "d1"}}
        self.answer = {"rules": [{"id": "r", "axis": "information", "label": "Revision",
                                  "attribute": "id", "matcher": "token", "value": "revision"}],
                       "exclusive_axes": [], "rationale": "revision naming", "limitations": []}
        self.calls = []

    def invoke(self, request):
        self.calls.append(request)
        return DecisionResult.create(request.identity, "b" * 32, self.answer)

    def port(self):
        from types import SimpleNamespace
        return RecordedCognitionDecisions(SimpleNamespace(invoke=self.invoke),
                                          research_id="intelligence:fixture", allow_model=True)

    def test_taxonomy_discovery_binds_actual_call_and_sample(self):
        result = TaxonomyDiscovery(self.port()).discover(self.partition, maximum=2)
        self.assertEqual(result["classification"]["classified_count"], 2)
        self.assertFalse(result["sample_complete"])
        self.assertEqual(result["specification"]["rules"][0]["source_ref"], "model-call:" + "b" * 32)
        self.assertEqual(self.calls[0].task, "discover_data_taxonomy")
        self.assertEqual(result["status"], "PROPOSED")

    def test_unsupported_rule_rejected(self):
        self.answer["rules"][0]["value"] = "invented"
        with self.assertRaises(ValueError):
            TaxonomyDiscovery(self.port()).discover(self.partition)

    def test_independent_direction_and_hallucinated_fields(self):
        self.answer = {"directions": [{"id": "revision", "name": "Revision",
                                       "mechanism": "Information diffusion", "hypothesis": "Underreaction",
                                       "falsification": "No robust effect", "methods": ["ranking"],
                                       "field_roles": [{"role": "primary", "information_type": "revision",
                                                        "candidate_fields": ["eps_revision"]}]}], "limitations": []}
        result = ResearchDirectionDiscovery(self.port()).discover(self.partition)
        self.assertEqual(result["directions"][0]["execution_status"], "UNVERIFIED")
        self.answer["directions"][0]["field_roles"][0]["candidate_fields"] = ["invented"]
        with self.assertRaises(ValueError):
            ResearchDirectionDiscovery(self.port()).discover(self.partition)

    def test_authorization_required(self):
        with self.assertRaises(ValueError):
            RecordedCognitionDecisions(None, research_id="intelligence:fixture")
