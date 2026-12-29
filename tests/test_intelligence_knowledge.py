"""Offline knowledge contracts; no model, BRAIN login, or simulation."""
from types import SimpleNamespace

from alpha_research.data_intelligence import DataIntelligence
from alpha_research.knowledge.classification_graph import ClassificationGraph
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from alpha_research.knowledge.taxonomy_publication import (
    CategoryTaxonomyPublication,
    ScopeDatasetTaxonomyPublication,
    TaxonomyPublication,
)
from alpha_research.research_intelligence import ResearchIntelligence
from tests.catalog_case import DATASETS, FIELDS
from tests.profile_case import ProfileCase


class KnowledgeContracts(ProfileCase):
    def setUp(self):
        super().setUp()
        self.fields[:]=[dict(id="eps_revision",type="MATRIX",dataset={"id":"demo"}),dict(id="eps_dispersion",type="VECTOR",dataset={"id":"demo"})]
        self.seed()
        self.directory()
        self.part=super().partition()
        self.digest=self.part["snapshot_sha256"]
        self.owner=self.namespace
        self.calls=[]
        self.fields=SimpleNamespace(field_partition=self.partition)
        self.taxonomy=TaxonomyPublication(self.fields,self.repo)
        self.research=ResearchIntelligence(self.fields,self.repo)

    def partition(self, *, region, delay, universe, dataset_id, refresh=False, retain=False):
        self.calls.append(retain)
        return {**self.part,"datasets":[],"categories":[],"cache_status":"fixture","snapshot_sha256":self.digest,
            "evidence":dict(self.part["evidence"],sha256=self.digest,retained=retain)}

    def rules(self, label="Revision"):
        return [{"id": "r", "axis": "information", "label": label, "attribute": "id",
                 "matcher": "token", "value": "revision", "source_ref": "fixture",
                 "source_sha256": self.digest}]

    def publish(self, label="Revision", expected=None):
        return self.taxonomy.publish(**self.scope, dataset_id="demo", rules=self.rules(label),
                                     producer="fixture", expected=expected)

    def key(self, kind="dataset_taxonomy", entity="default"):
        return KnowledgeKey(self.owner, self.client.base_url, **self.scope,
                            dataset_id="demo", kind=kind, entity_id=entity)

    def test_publish_reuse_conflict_and_compare_and_set(self):
        first = self.publish()
        self.assertEqual(first["status"], "PUBLISHED")
        self.assertEqual(self.publish()["status"], "CONFLICT")
        self.assertEqual(self.publish(expected=first["sha256"])["status"], "UNCHANGED")
        conflict = self.publish("Change")
        self.assertEqual(conflict["status"], "CONFLICT")
        self.assertEqual(self.repo.latest(self.key())["sha256"], first["sha256"])
        self.assertEqual(self.repo.conflicts(self.key())["items"][0]["proposed"], conflict["sha256"])
        self.assertEqual(self.repo.version(self.key(),conflict["sha256"])["status"],"NOT_FOUND")
        updated = self.publish("Change", expected=first["sha256"])
        self.assertEqual(updated["status"], "PUBLISHED")
        self.assertEqual(updated["sha256"], conflict["sha256"])
        self.assertEqual(self.repo.version(self.key(), first["sha256"])["status"], "AVAILABLE")

    def test_scope_dataset_taxonomy_covers_uncategorized_members_and_is_scope_bound(self):
        self.client.data["/data-sets"].append({"id":"other","name":"Unclassified","region":"USA","delay":1,"universe":"TOP"})
        self.refresh(DATASETS)
        part=super().partition(datasets=True)
        publisher=ScopeDatasetTaxonomyPublication(SimpleNamespace(scope_dataset_partition=lambda **kw:part),self.repo)
        receipt=publisher.publish(**self.scope,rules=self.rules(),producer="fixture")
        self.assertEqual(receipt["status"],"PUBLISHED")
        key=KnowledgeKey.from_evidence(part["evidence"],"scope_dataset_taxonomy","default")
        self.assertEqual(len(self.repo.latest(key)["record"]["body"]["member_inputs"]),2)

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
        self.owner = "d" * 64
        with self.assertRaises(ValueError):self.repo.conflicts(self.key())

    def test_conflict_history_rejects_damaged_record_and_missing_proposal(self):
        self.publish()
        self.publish("Change")
        with self.assertRaises(ValueError):self.repo.version(self.key(),"bad")
        self.assertNotEqual(self.repo.version(self.key(),"0"*64)["status"],"AVAILABLE")
        self.assertEqual(self.repo.conflicts(self.key())["total"],1)

    def test_lost_latest_index_requires_explicit_verified_version_selection(self):
        first=self.publish()
        self.assertEqual(self.repo.history(self.key())["pointer_status"],"AVAILABLE")
        self.assertNotEqual(self.repo.version(self.key(),"f"*64)["status"],"AVAILABLE")
        self.assertEqual(self.repo.latest(self.key())["sha256"],first["sha256"])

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
        result = app.history(**self.scope, dataset_id="demo", view="conflicts")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["evidence_status"], "VERIFIED_HISTORICAL")
        self.assertNotIn("catalog_evidence", result["items"][0])
        with self.assertRaises(ValueError):
            app.history(**self.scope, dataset_id="demo", view="unknown")

    def test_profile_optional_knowledge_and_stale_source(self):
        service = DataIntelligence(SimpleNamespace(), self.fields, self.repo)
        self.assertEqual(service.dataset(**self.scope, dataset_id="demo")["taxonomy_status"], "NOT_FOUND")
        published = self.publish()
        profile = service.dataset(**self.scope, dataset_id="demo")
        self.assertEqual(profile["taxonomy_status"], "PROPOSED")
        self.assertEqual(profile["taxonomy_sha256"], published["sha256"])
        self.assertEqual(profile["research_classification"]["classified_count"], 1)
        self.digest = "c" * 64
        profile = service.dataset(**self.scope, dataset_id="demo")
        self.assertEqual(profile["taxonomy_status"], "STALE")
        self.assertIsNone(profile["research_classification"])
        self.assertEqual(profile["scanned_field_count"], 2)

    def test_account_isolation_and_tampered_record(self):
        first=self.publish()
        key=self.key()
        self.owner="d"*64
        with self.assertRaises(ValueError):self.repo.latest(self.key())
        record=self.repo.latest(key)["record"]
        record["key"]["entity_id"]="forged"
        with self.assertRaises(ValueError):self.repo.publish(key,record,expected=first["sha256"])
        self.assertEqual(self.repo.latest(key)["sha256"],first["sha256"])

    def test_independent_research_direction(self):
        direction = {"name": "Revision", "mechanism": "Information diffusion",
                     "hypothesis": "Revisions may be underreacted to",
                     "falsification": "No robust effect under predefined controls",
                     "field_roles": [{"role": "primary", "information_type": "revision",
                                      "candidate_fields": ["eps_revision"]}],
                     "methods": ["ranking"]}
        result = self.research.publish_direction(**self.scope, dataset_id="demo", direction_id="revision",
                                                 direction=direction, producer="fixture")
        self.assertEqual(result["status"], "PUBLISHED")
        self.assertEqual(result["direction"]["execution_status"], "UNVERIFIED")
        self.assertEqual(self.repo.latest(self.key())["status"], "NOT_FOUND")
        self.assertEqual(self.repo.latest(self.key("research_direction", "revision"))["status"], "AVAILABLE")
        direction["field_roles"][0]["candidate_fields"] = ["invented"]
        with self.assertRaises(ValueError):
            self.research.publish_direction(**self.scope, dataset_id="demo", direction_id="other",
                                            direction=direction, producer="fixture")

    def test_category_taxonomy_and_graph(self):
        part=super().partition(datasets=True)
        part["evidence"].update(kind="dataset_catalog",category_id="analyst")
        categories=SimpleNamespace(category_partition=lambda **kw:part)
        rules=[dict(self.rules()[0],value="demo")]
        publication=CategoryTaxonomyPublication(categories,self.repo)
        self.assertEqual(publication.publish(**self.scope,category_id="analyst",rules=rules,producer="fixture")["status"],"PUBLISHED")
        graph=ClassificationGraph(self.fields,categories,self.repo)
        self.assertTrue(graph.query(**self.scope,category_id="analyst",limit=1))

    def test_incremental_taxonomy_matches_full_reclassification(self):
        from alpha_research.knowledge.taxonomy import Taxonomy
        from alpha_research.knowledge.taxonomy_refresh import TaxonomyRefresh
        first = self.publish()
        self.client.data["/data-fields"]=[dict(id="eps_revision",type="VECTOR",dataset={"id":"demo"}), dict(id="new_revision",type="MATRIX",dataset={"id":"demo"})]
        self.refresh(FIELDS)
        partition=super().partition()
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
        self.client.data["/data-fields"]=[dict(id="eps_revision",type="VECTOR",dataset={"id":"demo"}), dict(id="new_revision",type="MATRIX",dataset={"id":"demo"})]
        self.refresh(FIELDS)
        partition=super().partition()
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
        self.research.publish_direction(**self.scope, dataset_id="demo", direction_id="revision",
                                        direction=direction, producer="fixture")
        partition = self.partition(**self.scope, dataset_id="demo")
        self.assertEqual(self.repo.directions(partition)["items"][0]["direction_id"], "revision")
        self.assertEqual(self.repo.directions(partition)["items"][0]["status"], "AVAILABLE")
        partition["snapshot_sha256"] = "d" * 64
        self.assertEqual(self.repo.directions(partition)["items"][0]["status"], "STALE")

    def test_optional_knowledge_error_does_not_block_profile(self):
        def unavailable(key):
            raise OSError("fixture")
        service = DataIntelligence(SimpleNamespace(), self.fields, SimpleNamespace(latest=unavailable))
        result = service.dataset(**self.scope, dataset_id="demo")
        self.assertEqual(result["taxonomy_status"], "UNAVAILABLE")
        self.assertEqual(result["scanned_field_count"], 2)
