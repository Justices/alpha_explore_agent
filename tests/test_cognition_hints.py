"""Optional knowledge cannot become a cognition admission dependency."""
import unittest
from types import SimpleNamespace
from alpha_research.knowledge.cognition_hints import CognitionHints
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal
from alpha_research.knowledge.taxonomy import Taxonomy


class CognitionHintsTests(unittest.TestCase):
    def setUp(self):
        self.partition = {"rows": [{"id": "eps_revision"}], "snapshot_sha256": "a" * 64,
                          "evidence": {"kind": "field_catalog", "account_namespace": "b" * 64,
                                       "origin": "https://example.invalid",
                                       "scope": {"region": "USA", "delay": 1, "universe": "TOP3000"},
                                       "dataset_id": "d1", "sha256": "a" * 64, "retained": True,
                                       "observed_at": "2026-01-01T00:00:00+00:00"}}

    def test_missing_or_broken_knowledge_degrades(self):
        def broken(key):
            raise OSError("fixture")
        reader = SimpleNamespace(latest=broken)
        self.assertEqual(CognitionHints(reader, None).read(self.partition, "research_cognition")["status"], "UNAVAILABLE")
        reader.latest = lambda key: {"status": "NOT_FOUND"}
        self.assertEqual(CognitionHints(reader, None).read(self.partition, "research_cognition")["items"], [])

    def test_current_classification_only(self):
        taxonomy = Taxonomy([{"id": "r", "axis": "information", "label": "Revision",
                              "attribute": "id", "matcher": "token", "value": "revision",
                              "source_ref": "fixture", "source_sha256": "a" * 64}])
        key = KnowledgeKey.from_evidence(self.partition["evidence"], "dataset_taxonomy", "default")
        body = {"specification": taxonomy.specification(), "classification": taxonomy.classify(self.partition["rows"])}
        record = proposal(key, self.partition["evidence"], body, "fixture")
        reader = SimpleNamespace(latest=lambda _: {"status": "AVAILABLE", "sha256": "c" * 64, "record": record})
        hints = CognitionHints(reader, None)
        result = hints.read(self.partition, "research_cognition")
        self.assertEqual(result["status"], "AVAILABLE")
        self.assertEqual(result["items"][0]["groups"][0]["member_ids"], ["eps_revision"])
        self.partition["snapshot_sha256"] = "d" * 64
        self.assertEqual(hints.read(self.partition, "research_cognition")["status"], "STALE")
