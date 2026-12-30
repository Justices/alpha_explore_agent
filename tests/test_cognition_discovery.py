"""Offline discovery contracts with recorded decision substitutes."""
from types import SimpleNamespace
from uuid import uuid4

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.domain.task_execution import ExecutionGrant
from alpha_research.knowledge.direction_discovery import ResearchDirectionDiscovery
from alpha_research.knowledge.research_pattern_discovery import ResearchPatternDiscovery
from alpha_research.knowledge.taxonomy_discovery import TaxonomyDiscovery
from tests.postgresql_instance import checkpoint_evidence
from tests.profile_case import ProfileCase


class CognitionDiscoveryTests(ProfileCase):
    def setUp(self):
        super().setUp()
        self.partition = {"rows": [{"id": "eps_revision"}, {"id": "eps_mean"}, {"id": "revenue_revision"}],
                          "snapshot_sha256": "a" * 64,
                          "scope": {"region": "USA", "delay": 1, "universe": "TOP3000"},
                          "evidence": {"kind": "field_catalog", "dataset_id": "d1"}}
        self.answer = {"rules": [{"id": "r", "axis": "information", "label": "Revision",
                                  "attribute": "id", "matcher": "token", "value": "revision"}],
                       "exclusive_axes": [], "rationale": "revision naming", "limitations": []}
        self.calls = []

    def invoke(self, request):
        self.calls.append(SimpleNamespace(task=request))
        return checkpoint_evidence(decision=self.answer, call_id="b"*32, research_id="intelligence:mock")

    def port(self):
        return SimpleNamespace(decide=lambda task,context:self.invoke(task))

    def bind_fields(self):
        self.fields[:]=[{"type":"MATRIX",**r,"dataset":{"id":"demo"}} for r in self.partition["rows"]]
        self.seed()
        self.directory()
        self.partition.update(super().partition())
        return self.repo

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

    def test_field_semantics_publish_exact_field_and_leave_missing_description_unknown(self):
        from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
        from alpha_research.state.fingerprint import fingerprint_json

        self.partition["rows"] = [
            {"id": "eps_revision", "description": "Analyst EPS estimate revision", "type": "MATRIX"},
            {"id": "opaque", "type": "MATRIX"},
        ]
        self.partition["cognition_schema_version"] = 3
        self.partition["knowledge_hints"] = {"status": "NOT_FOUND", "items": []}
        self.partition["evidence"].update(account_namespace="b" * 64, origin="https://example.invalid",
            scope=self.partition["scope"], sha256=self.partition["snapshot_sha256"],
            observed_at="2026-01-01T00:00:00+00:00", retained=True)
        answers = {
            "discover_data_taxonomy_v2": {**self.answer, "semantic_profile": {"claims": [], "relations": []}},
            "discover_field_semantics_v1": {"claims": [{"axis": "economic_domain",
                "statement": "Analyst expectations", "limitations": "Description-based interpretation"}],
                "limitations": ["Raw values and timing have not been measured"]},
        }
        repository=self.bind_fields()
        response=answers["discover_field_semantics_v1"]
        response["claims"][0].update(axis="economic_object",support_member_ids=["eps_revision"])
        self.preview(seed=False)
        self.activate()
        report=self.build(invoke=lambda req,cid:ProviderResponse.create(response,usage={"input_tokens":50,"output_tokens":30}))
        self.assertEqual((report["unknown"],report["model_calls"]),(1,1))
        key = KnowledgeKey.from_evidence(self.partition["evidence"], "field_semantics", "eps_revision")
        saved = repository.latest(key)["record"]["body"]
        self.assertEqual(saved["source_definition_sha256"], fingerprint_json(self.partition["rows"][0]))
        self.assertEqual(saved["claims"][0]["evidence_kind"], "SEMANTIC_INFERRED")
        self.assertEqual(saved["observations_status"], "UNKNOWN")
        from alpha_research.knowledge.field_semantic_query import FieldSemanticQuery
        query = FieldSemanticQuery(repository)
        exact = [{"id": "eps_revision", "definition_sha256": saved["source_definition_sha256"]}]
        self.assertEqual(query.read(self.partition, exact)[0]["semantic_status"], "PROPOSED")
        changed = [{"id": "eps_revision", "definition_sha256": "d" * 64}]
        self.assertEqual(query.read(self.partition, changed)[0]["semantic_status"], "UNAVAILABLE")
        self.partition["snapshot_sha256"] = "e" * 64
        self.assertEqual(query.read(self.partition, exact)[0]["semantic_status"], "STALE")
        self.partition["snapshot_sha256"] = self.partition["evidence"]["sha256"]
        from alpha_research.application.research_knowledge import ResearchKnowledge
        pinned = {**self.partition, "status": "AVAILABLE"}
        gateway = SimpleNamespace(call=lambda command, **kwargs: pinned)
        hints = ResearchKnowledge(repository, gateway).capture(scope=self.partition["scope"], dataset_id="demo",
            binding=SimpleNamespace(parameters={}), fields=self.partition["rows"])
        self.assertTrue(any(item["kind"] == "field_semantics" and item["field_id"] == "eps_revision"
                            for item in hints["items"]))
        from workbench.application.intelligence import WorkbenchIntelligence
        app = WorkbenchIntelligence.__new__(WorkbenchIntelligence)
        app.catalog = SimpleNamespace(field_partition=lambda **kwargs: self.partition)
        app.field_semantics = query
        page = {"scope": self.partition["scope"], "partition_dataset_id": "demo",
                "snapshot_sha256": self.partition["snapshot_sha256"], "items": exact}
        self.assertEqual(app.enrich_fields(page)["items"][0]["semantic_status"], "PROPOSED")
        self.assertEqual(app.enrich_fields({**page, "snapshot_sha256": "e" * 64})["items"][0]["semantic_status"],
                         "UNAVAILABLE")
        missing = KnowledgeKey.from_evidence(self.partition["evidence"], "field_semantics", "opaque")
        self.assertEqual(repository.latest(missing)["status"],"AVAILABLE")
        opaque = [{"id": "opaque", "definition_sha256": fingerprint_json(self.partition["rows"][1])}]
        self.assertEqual(query.read(self.partition, opaque)[0]["semantic_status"], "UNKNOWN")

    def test_research_methods_and_patterns_are_versioned_unverified_assets(self):
        from alpha_research.knowledge.intelligence_contracts import KnowledgeKey


        self.partition["cognition_schema_version"] = 3
        self.partition["knowledge_hints"] = {"status": "NOT_FOUND", "items": []}
        self.partition["evidence"].update(account_namespace="b" * 64, origin="https://example.invalid",
            scope=self.partition["scope"], sha256=self.partition["snapshot_sha256"],
            observed_at="2026-01-01T00:00:00+00:00", retained=True)
        direction = {"id": "revision", "name": "Revision", "mechanism": "Information diffusion",
                     "hypothesis": "Underreaction", "falsification": "No effect",
                     "field_roles": [{"role": "primary", "information_type": "estimate revision",
                                      "candidate_fields": ["eps_revision"]}], "methods": ["ranking"]}
        asset_answer = {"methods": [{"id": "ranking", "name": "Ranking", "purpose": "Compare revisions",
            "preconditions": "Comparable observations", "limitations": "Untested"}],
            "patterns": [{"id": "revision_rank", "name": "Revision rank", "direction_id": "revision",
                "field_ids": ["eps_revision"], "construction": "Rank revision information",
                "expected_behavior": "Slower adjustment", "falsification": "No effect",
                "limitations": "No backtest"}], "limitations": ["Conceptual only"]}
        def decide(task, context):
            return {"decision": {"directions": [direction], "limitations": []}
                    if task == "discover_research_directions_v2" else asset_answer,
                    "call_id": "c" * 32, "research_id": "intelligence:fixture"}
        port = SimpleNamespace(decide=decide)
        repository = self.bind_fields()
        req=dict(self.scope, dataset_id="demo",workflow="research_cognition",allow_model_call=True,operation_id=uuid4().hex,
                  include_signal_patterns=True,maximum=50,lead="codex",executor="codex")
        task=self.profiles.discover(req,self.snapshot,self.workspace)
        with self.source.planning(req["operation_id"]) as source:
            plan=source.load()
        running=self.writer.prepare(self.claim(task),self.lease,process_id=101)
        grant=ExecutionGrant.from_session(running,self.lease)
        def invoke(request,call_id):
            return ProviderResponse.create(decide(request.task,None)["decision"],usage={"input_tokens":45,"output_tokens":15})
        out=self.profiles.run(grant,plan["state_sha256"],self.snapshot,invoke=invoke,check_stop=lambda:None)
        self.assertTrue(out["receipts"])
        for kind, identifier in (("research_method", "ranking"), ("signal_pattern", "revision_rank")):
            key = KnowledgeKey.from_evidence(self.partition["evidence"], kind, identifier)
            body = repository.latest(key)["record"]["body"]
            self.assertEqual(body["execution_status"], "UNVERIFIED")
            self.assertEqual(body["evidence_kind"], "SEMANTIC_INFERRED")
        from alpha_research.knowledge.research_asset_hints import ResearchAssetHints
        hints = ResearchAssetHints(repository).read(self.partition, {"eps_revision"})
        self.assertEqual({row["kind"] for row in hints["items"]}, {"research_method", "signal_pattern"})
        self.assertTrue(all(row["execution_status"] == "UNVERIFIED" for row in hints["items"]))
        self.assertFalse(any(row["kind"] == "signal_pattern" for row in
                             ResearchAssetHints(repository).read(self.partition, {"other"})["items"]))
        from alpha_research.application.research_knowledge import ResearchKnowledge
        pinned = {**self.partition, "status": "AVAILABLE"}
        gateway = SimpleNamespace(call=lambda command, **kwargs: pinned)
        consumed = ResearchKnowledge(repository, gateway).capture(scope=self.partition["scope"], dataset_id="demo",
            binding=SimpleNamespace(parameters={}), fields=self.partition["rows"])
        self.assertTrue(any(row["kind"] == "signal_pattern" for row in consumed["items"]))
        asset_answer["patterns"][0]["field_ids"] = ["invented"]
        with self.assertRaises(ValueError):
            ResearchPatternDiscovery(port).discover(self.partition, [direction])
