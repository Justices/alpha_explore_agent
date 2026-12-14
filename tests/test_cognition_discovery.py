"""Offline discovery contracts with recorded decision substitutes."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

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
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.batch = self.root / "cognition-batch"
        self.batch.mkdir()

    def invoke(self, request):
        self.calls.append(request)
        return DecisionResult.create(request.identity, "b" * 32, self.answer)

    def port(self):
        return RecordedCognitionDecisions(SimpleNamespace(invoke=self.invoke),
                                          research_id="intelligence:fixture", batch_dir=self.batch, allow_model=True)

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

    def test_discovery_publication_with_existing_recorded_mock(self):
        from alpha_research.application.model_factory import build_model_invocations
        from alpha_research.integrations.model.providers.mock import MockModelProvider
        from alpha_research.application.data_cognition import DataCognition
        from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
        from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
        self.partition["evidence"].update(account_namespace="b" * 64, origin="https://example.invalid",
                                         scope=self.partition["scope"], sha256=self.partition["snapshot_sha256"],
                                         observed_at="2026-01-01T00:00:00+00:00", retained=True)
        provider = MockModelProvider({"provider": "mock", "responses": {"discover_data_taxonomy": self.answer}})
        invocations = build_model_invocations(provider, self.root,
            governance={"max_calls": 1, "max_reported_tokens": 4096, "failover": "manual"})
        port = RecordedCognitionDecisions(invocations, research_id="intelligence:mock",
                                          batch_dir=self.batch, allow_model=True)
        repository = IntelligenceRepository(self.root)
        fields = SimpleNamespace(field_partition=lambda **kwargs: self.partition)
        use_case = DataCognition(fields, SimpleNamespace(), TaxonomyDiscovery(port), repository)
        result = use_case.discover_and_publish(**self.partition["scope"], dataset_id="d1")
        self.assertEqual(result["status"], "PUBLISHED")
        key = KnowledgeKey.from_evidence(self.partition["evidence"], "dataset_taxonomy", "default")
        saved = repository.latest(key)["record"]
        self.assertEqual(saved["body"]["discovery"]["lineage"]["research_id"], "intelligence:mock")
        self.assertEqual(saved["body"]["discovery"]["catalog_sha256"], "a" * 64)
        self.assertEqual(saved["body"]["classification"]["classified_count"], 2)

    def test_versioned_semantic_claims_are_proposals_not_observations(self):
        self.partition["cognition_schema_version"] = 2
        self.partition["knowledge_hints"] = {"status": "NOT_FOUND", "items": []}
        self.answer["semantic_profile"] = {
            "claims": [{"axis": "economic_domain", "statement": "Analyst revisions",
                        "support_member_ids": ["eps_revision"], "limitations": "Name inference only"}],
            "relations": [{"source": "eps_revision", "target": "revenue_revision",
                           "type": "COMPLEMENTS", "mechanism": "Different forecast objects",
                           "limitations": "No joint observations", "verification_question": "Do revisions align?"}]}
        result = TaxonomyDiscovery(self.port()).discover(self.partition)
        self.assertEqual(self.calls[-1].task, "discover_data_taxonomy_v2")
        self.assertEqual(result["semantic_profile"]["observations_status"], "UNKNOWN")
        self.assertEqual(result["semantic_profile"]["relations"][0]["status"], "PROPOSED")
        self.answer["semantic_profile"]["relations"][0]["target"] = "invented"
        with self.assertRaises(ValueError):
            TaxonomyDiscovery(self.port()).discover(self.partition)

    def test_authorization_required(self):
        with self.assertRaises(ValueError):
            RecordedCognitionDecisions(None, research_id="intelligence:fixture")
