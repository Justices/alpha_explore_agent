"""Offline knowledge contracts; no model, BRAIN login, or simulation."""
from pathlib import Path
from tests.portable_temp import TemporaryDirectory
from types import SimpleNamespace
import unittest

from alpha_research.data_intelligence import DataIntelligence
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.knowledge.taxonomy_publication import (
    TaxonomyPublication, CategoryTaxonomyPublication, ScopeDatasetTaxonomyPublication,
)
from alpha_research.knowledge.classification_graph import ClassificationGraph
from alpha_research.research_intelligence import ResearchIntelligence
from alpha_research.state.filesystem import LocalFileSystem


class KnowledgeContracts(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = IntelligenceRepository(Path(temp.name))
        self.scope = {"region": "USA", "delay": 1, "universe": "TOP3000"}
        self.digest = "a" * 64
        self.account = "b" * 64
        self.calls = []
        self.fields = SimpleNamespace(field_partition=self.partition)
        self.taxonomy = TaxonomyPublication(self.fields, self.repo)
        self.research = ResearchIntelligence(self.fields, self.repo)

    def partition(self, *, region, delay, universe, dataset_id, refresh=False, retain=False):
        scope = {"region": region, "delay": delay, "universe": universe}
        self.calls.append(retain)
        return {"scope": scope, "dataset": {"id": dataset_id}, "datasets": [],
                "categories": [], "observed_at": "2026-01-01T00:00:00+00:00",
                "cache_status": "fixture", "snapshot_sha256": self.digest,
                "rows": [{"id": "eps_revision", "type": "MATRIX"},
                         {"id": "eps_dispersion", "type": "VECTOR"}],
                "evidence": {"kind": "field_catalog", "account_namespace": self.account,
                             "origin": "https://example.invalid", "scope": scope,
                             "dataset_id": dataset_id, "sha256": self.digest,
                             "retained": retain, "observed_at": "2026-01-01T00:00:00+00:00"}}

    def rules(self, label="Revision"):
        return [{"id": "r", "axis": "information", "label": label, "attribute": "id",
                 "matcher": "token", "value": "revision", "source_ref": "fixture",
                 "source_sha256": self.digest}]

    def publish(self, label="Revision", expected=None):
        return self.taxonomy.publish(**self.scope, dataset_id="d1", rules=self.rules(label),
                                     producer="fixture", expected=expected)

    def key(self, kind="dataset_taxonomy", entity="default"):
        return KnowledgeKey(self.account, "https://example.invalid", **self.scope,
                            dataset_id="d1", kind=kind, entity_id=entity)

    def test_publish_reuse_conflict_and_compare_and_set(self):
        first = self.publish()
        self.assertEqual(first["status"], "PUBLISHED")
        self.assertEqual(self.publish()["status"], "UNCHANGED")
        conflict = self.publish("Change")
        self.assertEqual(conflict["status"], "CONFLICT")
        self.assertEqual(self.repo.latest(self.key())["sha256"], first["sha256"])
        self.assertEqual(self.repo.version(self.key(), conflict["sha256"])["status"], "AVAILABLE")
        updated = self.publish("Change", expected=first["sha256"])
        self.assertEqual(updated["status"], "PUBLISHED")
        self.assertEqual(updated["sha256"], conflict["sha256"])
        self.assertEqual(self.repo.version(self.key(), first["sha256"])["status"], "AVAILABLE")

    def test_scope_dataset_taxonomy_covers_uncategorized_members_and_is_scope_bound(self):
        rows = [{"id": "d1", "name": "Analyst data", "category": {"id": "analyst"}},
                {"id": "d2", "name": "Uncategorized data"}]
        def scope_partition(*, region, delay, universe, retain=False):
            scope = {"region": region, "delay": delay, "universe": universe}
            return {"rows": rows, "snapshot_sha256": self.digest, "scope": scope,
                    "evidence": {"kind": "dataset_scope_catalog", "scope": scope,
                                 "account_namespace": self.account,
                                 "origin": "https://example.invalid", "sha256": self.digest,
                                 "retained": retain, "observed_at": "2026-01-01T00:00:00+00:00"}}
        publisher = ScopeDatasetTaxonomyPublication(
            SimpleNamespace(scope_dataset_partition=scope_partition), self.repo)
        first = publisher.publish(**self.scope, rules=self.rules(), producer="fixture")
        self.assertEqual(first["status"], "PUBLISHED")
        key = KnowledgeKey(self.account, "https://example.invalid", **self.scope,
                           dataset_id=None, kind="scope_dataset_taxonomy", entity_id="default")
        saved = self.repo.latest(key)["record"]
        members = saved["body"]["classified_profiles"]["dataset_members"]
        self.assertEqual({row["dataset_id"] for row in members}, {"d1", "d2"})
        self.assertIsNone(members[1]["category_id"])
        self.assertEqual(publisher.publish(**self.scope, rules=self.rules(),
                                          producer="fixture")["status"], "UNCHANGED")
        with self.assertRaises(ValueError):
            KnowledgeKey.from_evidence({**saved["evidence"], "kind": "dataset_catalog"},
                                       "scope_dataset_taxonomy", "default")
        for restricted in ({"category_id": "analyst"}, {"dataset_id": "d1"}):
            with self.assertRaises(ValueError):
                KnowledgeKey.from_evidence({**saved["evidence"], **restricted},
                                           "scope_dataset_taxonomy", "default")

    def test_conflict_history_is_bound_to_versions_and_account(self):
        first = self.publish()
        conflict = self.publish("Change")
        page = self.repo.conflicts(self.key(), limit=1)
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["next_offset"], None)
        self.assertEqual(page["items"][0]["proposed"], conflict["sha256"])
        self.assertEqual(page["items"][0]["current_at_conflict"], first["sha256"])
        self.assertFalse(page["items"][0]["proposed_is_latest"])
        self.publish("Change", expected=first["sha256"])
        self.assertTrue(self.repo.conflicts(self.key())["items"][0]["proposed_is_latest"])
        self.account = "d" * 64
        self.assertEqual(self.repo.conflicts(self.key())["items"], [])

    def test_conflict_history_rejects_damaged_record_and_missing_proposal(self):
        self.publish()
        conflict = self.publish("Change")
        path = next(LocalFileSystem.path(self.repo.root).rglob("conflicts/*.json"))
        original = path.read_bytes()
        path.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.repo.conflicts(self.key())
        path.write_bytes(original)
        proposal = next(LocalFileSystem.path(self.repo.root).rglob(conflict["sha256"] + ".json"))
        proposal.unlink()
        with self.assertRaises(ValueError):
            self.repo.conflicts(self.key())

    def test_lost_latest_index_requires_explicit_verified_version_selection(self):
        first = self.publish()
        latest = next(self.repo.root.rglob("latest.json"))
        with self.assertRaisesRegex(ValueError, "cannot be replaced"):
            self.repo.recover_latest(self.key(), first["sha256"])
        latest.unlink()
        history = self.repo.history(self.key())
        self.assertEqual(history["pointer_status"], "NOT_FOUND")
        self.assertEqual(history["items"][0]["sha256"], first["sha256"])
        self.assertEqual(self.repo.recover_latest(self.key(), first["sha256"])["status"], "MANUALLY_SELECTED")
        latest.write_text("{}", encoding="utf-8")
        self.assertEqual(self.repo.history(self.key())["pointer_status"], "UNAVAILABLE")
        with self.assertRaisesRegex(ValueError, "damaged-index"):
            self.repo.recover_latest(self.key(), first["sha256"])
        self.assertTrue(self.repo.recover_latest(self.key(), first["sha256"],
                                                 replace_damaged=True)["replaced_damaged"])
        self.assertEqual(self.repo.latest(self.key())["sha256"], first["sha256"])
        latest.unlink()
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.repo.recover_latest(self.key(), "0" * 64)

    def test_workbench_conflict_view_verifies_historical_catalog(self):
        from workbench.application.intelligence import WorkbenchIntelligence

        self.publish()
        self.publish("Change")
        catalog = SimpleNamespace(
            field_partition=self.partition,
            verify_catalog_evidence=lambda evidence: {"status": "VERIFIED_HISTORICAL"},
        )
        app = WorkbenchIntelligence.__new__(WorkbenchIntelligence)
        app.catalog = catalog
        app.repository = self.repo
        result = app.history(**self.scope, dataset_id="d1", view="conflicts")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["evidence_status"], "VERIFIED_HISTORICAL")
        self.assertNotIn("catalog_evidence", result["items"][0])
        with self.assertRaises(ValueError):
            app.history(**self.scope, dataset_id="d1", view="unknown")

    def test_profile_optional_knowledge_and_stale_source(self):
        service = DataIntelligence(SimpleNamespace(), self.fields, self.repo)
        self.assertEqual(service.dataset(**self.scope, dataset_id="d1")["taxonomy_status"], "NOT_FOUND")
        published = self.publish()
        profile = service.dataset(**self.scope, dataset_id="d1")
        self.assertEqual(profile["taxonomy_status"], "PROPOSED")
        self.assertEqual(profile["taxonomy_sha256"], published["sha256"])
        self.assertEqual(profile["research_classification"]["classified_count"], 1)
        self.digest = "c" * 64
        profile = service.dataset(**self.scope, dataset_id="d1")
        self.assertEqual(profile["taxonomy_status"], "STALE")
        self.assertIsNone(profile["research_classification"])
        self.assertEqual(profile["scanned_field_count"], 2)

    def test_account_isolation_and_tampered_record(self):
        first = self.publish()
        key = self.key()
        self.account = "d" * 64
        self.assertEqual(self.repo.latest(self.key())["status"], "NOT_FOUND")
        version = next(LocalFileSystem.path(self.repo.root).rglob(first["sha256"] + ".json"))
        version.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.repo.latest(key)

    def test_independent_research_direction(self):
        direction = {"name": "Revision", "mechanism": "Information diffusion",
                     "hypothesis": "Revisions may be underreacted to",
                     "falsification": "No robust effect under predefined controls",
                     "field_roles": [{"role": "primary", "information_type": "revision",
                                      "candidate_fields": ["eps_revision"]}],
                     "methods": ["ranking"]}
        result = self.research.publish_direction(**self.scope, dataset_id="d1", direction_id="revision",
                                                 direction=direction, producer="fixture")
        self.assertEqual(result["status"], "PUBLISHED")
        self.assertEqual(result["direction"]["execution_status"], "UNVERIFIED")
        self.assertEqual(self.repo.latest(self.key())["status"], "NOT_FOUND")
        self.assertEqual(self.repo.latest(self.key("research_direction", "revision"))["status"], "AVAILABLE")
        direction["field_roles"][0]["candidate_fields"] = ["invented"]
        with self.assertRaises(ValueError):
            self.research.publish_direction(**self.scope, dataset_id="d1", direction_id="other",
                                            direction=direction, producer="fixture")

    def test_category_taxonomy_and_graph(self):
        def category_partition(*, region, delay, universe, category_id, refresh=False, retain=False):
            return {"rows": [{"id": "analyst1", "name": "revision"},
                             {"id": "analyst2", "name": "other"}],
                    "snapshot_sha256": self.digest, "observed_at": "2026-01-01T00:00:00+00:00",
                    "evidence": {"kind": "dataset_catalog", "account_namespace": self.account,
                                 "origin": "https://example.invalid", "scope": self.scope,
                                 "category_id": category_id, "sha256": self.digest,
                                 "retained": retain, "observed_at": "2026-01-01T00:00:00+00:00"}}
        categories = SimpleNamespace(category_partition=category_partition)
        rules = self.rules()
        rules[0]["attribute"] = "name"
        receipt = CategoryTaxonomyPublication(categories, self.repo).publish(
            **self.scope, category_id="analyst", rules=rules, producer="fixture")
        self.assertEqual(receipt["status"], "PUBLISHED")
        self.assertEqual(receipt["classification"]["classified_count"], 1)
        graph = ClassificationGraph(self.fields, categories, self.repo)
        page = graph.query(**self.scope, category_id="analyst", limit=1)
        self.assertEqual({edge["evidence_kind"] for edge in page["edges"]}, {"PLATFORM", "SEMANTIC_INFERRED"})
        self.assertEqual(page["next_offset"], 1)
        final = graph.query(**self.scope, category_id="analyst", limit=1, offset=1, version=page["version"])
        self.assertEqual(len(final["edges"]), 1)
        self.assertIsNone(final["next_offset"])
        with self.assertRaises(ValueError):
            graph.query(**self.scope, category_id="analyst", limit=1, offset=1, version="wrong")

    def test_incremental_taxonomy_matches_full_reclassification(self):
        from alpha_research.knowledge.taxonomy import Taxonomy
        from alpha_research.knowledge.taxonomy_refresh import TaxonomyRefresh
        first = self.publish()
        partition = self.partition(**self.scope, dataset_id="d1", retain=True)
        partition["rows"] = [{"id": "eps_revision", "type": "VECTOR"},
                             {"id": "new_revision", "type": "MATRIX"}]
        partition["snapshot_sha256"] = partition["evidence"]["sha256"] = "c" * 64
        result = TaxonomyRefresh(self.repo, self.repo).refresh(
            partition, "dataset_taxonomy", expected=first["sha256"], producer="fixture")
        self.assertEqual(result["status"], "PUBLISHED")
        self.assertEqual((result["reused"], result["classified"], result["removed"], result["added"]), (1, 1, 1, 1))
        taxonomy = Taxonomy(self.rules())
        self.assertEqual(result["classification"], taxonomy.classify(partition["rows"]))
        history = self.repo.history(self.key())
        self.assertEqual(history["total"], 2)
        self.assertEqual(history["current"], result["sha256"])

    def test_incremental_refresh_falls_back_if_prior_archive_unavailable(self):
        from alpha_research.knowledge.taxonomy_refresh import TaxonomyRefresh
        first = self.publish()
        partition = self.partition(**self.scope, dataset_id="d1", retain=True)
        partition["snapshot_sha256"] = partition["evidence"]["sha256"] = "c" * 64
        def unavailable(evidence):
            raise OSError("fixture")
        result = TaxonomyRefresh(self.repo, self.repo, verify=unavailable).refresh(
            partition, "dataset_taxonomy", expected=first["sha256"], producer="fixture")
        self.assertEqual(result["prior_evidence_status"], "UNAVAILABLE")
        self.assertEqual(result["reused"], 0)
        self.assertEqual(result["classified"], 2)

    def test_independent_direction_list(self):
        direction = {"name": "Revision", "mechanism": "Information diffusion",
                     "hypothesis": "Potential underreaction", "falsification": "No effect",
                     "field_roles": [{"role": "primary", "information_type": "revision",
                                      "candidate_fields": ["eps_revision"]}], "methods": ["ranking"]}
        self.research.publish_direction(**self.scope, dataset_id="d1", direction_id="revision",
                                        direction=direction, producer="fixture")
        partition = self.partition(**self.scope, dataset_id="d1")
        self.assertEqual(self.repo.directions(partition)["items"][0]["direction_id"], "revision")
        self.assertEqual(self.repo.directions(partition)["items"][0]["status"], "AVAILABLE")
        partition["snapshot_sha256"] = "d" * 64
        self.assertEqual(self.repo.directions(partition)["items"][0]["status"], "STALE")

    def test_optional_knowledge_error_does_not_block_profile(self):
        def unavailable(key):
            raise OSError("fixture")
        service = DataIntelligence(SimpleNamespace(), self.fields, SimpleNamespace(latest=unavailable))
        result = service.dataset(**self.scope, dataset_id="d1")
        self.assertEqual(result["taxonomy_status"], "UNAVAILABLE")
        self.assertEqual(result["scanned_field_count"], 2)


if __name__ == "__main__":
    unittest.main()
