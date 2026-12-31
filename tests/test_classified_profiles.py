"""Pure and repository-level contracts for the first data profile layer."""
from types import SimpleNamespace

from alpha_research.knowledge.classified_profiles import classified_profiles
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal
from alpha_research.knowledge.taxonomy import Taxonomy
from alpha_research.knowledge.taxonomy_publication import publish_classification
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery
from alpha_research.knowledge.taxonomy_refresh import TaxonomyRefresh
from tests.catalog_case import FIELDS
from tests.profile_case import ProfileCase


def evidence(kind="field_catalog", dataset="analyst10", sha="a"):
    return {"kind": kind, "sha256": sha * 64, "account_namespace": "b" * 64,
            "origin": "https://example.invalid",
            "scope": {"region": "USA", "delay": 1, "universe": "TOP3000"},
            "observed_at": "2026-01-01T00:00:00+00:00", "retained": True,
            **({"dataset_id": dataset} if kind == "field_catalog" else {"category_id": "analyst"})}


def rule(identity, axis, label, value):
    return {"id": identity, "axis": axis, "label": label, "attribute": "id",
            "matcher": "token", "value": value, "source_ref": "fixture", "source_sha256": "c" * 64}


class ClassifiedProfilesTests(ProfileCase):
    def setUp(self):
        super().setUp()
        self.ev = evidence()
        self.key = KnowledgeKey.from_evidence(self.ev, "dataset_taxonomy", "default")
        self.rows = [{"id": "eps_revision", "type": "MATRIX"}, {"id": "eps_mean", "type": "VECTOR"},
                     {"id": "revenue_revision", "type": "MATRIX"}, {"id": "opaque"}]
        self.tax = Taxonomy([rule("r1", "field_family", "earnings", "eps"),
                             rule("r2", "field_family", "revision", "revision")],
                            exclusive_axes=["field_family"])
        self.discovery = {"catalog_sha256": self.ev["sha256"], "semantic_profile": {"claims": [
            {"axis": "economic_domain", "statement": "EPS", "support_member_ids": ["eps_mean"],
             "limitations": "Only a representative", "evidence_kind": "SEMANTIC_INFERRED", "status": "PROPOSED"},
            {"axis": "time_basis", "statement": "Mixed", "support_member_ids": ["eps_mean", "revenue_revision"],
             "limitations": "Different families", "evidence_kind": "SEMANTIC_INFERRED", "status": "PROPOSED"}]}}

    def build(self, rows=None, ev=None, discovery=None):
        rows = self.rows if rows is None else rows
        ev = self.ev if ev is None else ev
        return classified_profiles(KnowledgeKey.from_evidence(ev, "dataset_taxonomy", "default"),
                                   ev, self.tax, self.tax.classify(rows), rows,
                                   discovery=self.discovery if discovery is None else discovery)

    def test_families_cover_members_without_counting_overlaps_twice(self):
        result = self.build()
        profile = result["dataset_profile"]
        self.assertEqual(profile["family_member_count"], 3)
        self.assertEqual(profile["without_family_count"], 1)
        self.assertEqual(profile["coverage"]["conflicting"], 1)
        self.assertEqual(profile["storage_type_counts"], {"MATRIX": 2, "VECTOR": 1, "UNKNOWN": 1})
        earnings, revision = result["field_families"]
        self.assertEqual(earnings["conflicting_member_ids"], ["eps_revision"])
        self.assertEqual(earnings["semantic_support_count"], 1)
        self.assertEqual(len(earnings["semantic_claims"]), 1)
        self.assertEqual(revision["semantic_status"], "UNKNOWN")
        self.assertEqual(earnings["observations_status"], "UNKNOWN")
        fields = {row["field_id"]: row for row in result["field_members"]}
        self.assertEqual(len(fields), result["coverage"]["total"])
        self.assertEqual(len(fields["eps_revision"]["family_ids"]), 2)
        self.assertEqual(fields["eps_revision"]["classification_status"], "CONFLICT")
        self.assertEqual(fields["opaque"]["classification_status"], "UNCLASSIFIED")
        self.assertEqual(fields["eps_mean"]["individual_semantic_status"], "UNKNOWN")
        self.assertNotIn("semantic_claims", fields["eps_mean"])

    def test_identity_stable_but_version_changes_and_stale_claims_are_excluded(self):
        first = self.build()["field_families"][0]
        later = self.build(self.rows + [{"id": "eps_future"}], evidence(sha="d"))
        second = later["field_families"][0]
        self.assertEqual(first["family_id"], second["family_id"])
        self.assertNotEqual(first["version"], second["version"])
        self.assertEqual(second["semantic_claims"], [])
        self.assertEqual(later["semantic_status"], "STALE")
        other = self.build(ev=evidence(dataset="other"))["field_families"][0]
        self.assertNotEqual(first["family_id"], other["family_id"])
        old_field = self.build()["field_members"][0]
        new_field = next(row for row in self.build(self.rows + [{"id": "eps_future"}])["field_members"]
                         if row["field_id"] == old_field["field_id"])
        self.assertEqual(old_field["profile_id"], new_field["profile_id"])
        changed = [{**row, "description": "updated"} if row["id"] == old_field["field_id"] else row
                   for row in self.rows]
        changed_field = next(row for row in self.build(changed)["field_members"]
                             if row["field_id"] == old_field["field_id"])
        self.assertNotEqual(old_field["version"], changed_field["version"])

    def test_category_member_profiles_do_not_inherit_group_claims(self):
        ev = evidence(kind="dataset_catalog")
        key = KnowledgeKey.from_evidence(ev, "category_taxonomy", "default")
        rows = [{"id": "eps_forecast"}, {"id": "opaque"}]
        taxonomy = Taxonomy([rule("r", "economic_domain", "earnings", "eps")])
        result = classified_profiles(key, ev, taxonomy, taxonomy.classify(rows), rows)
        self.assertEqual(result["coverage"]["total"], 2)
        self.assertEqual([row["classification_status"] for row in result["dataset_members"]],
                         ["PROPOSED", "UNCLASSIFIED"])
        self.assertTrue(all(row["individual_semantic_status"] == "UNKNOWN"
                            for row in result["dataset_members"]))

    def test_dataset_identity_matches_category_members_and_field_partition(self):
        ev = evidence(kind="dataset_catalog")
        rows = [{"id": "analyst10"}]
        tax = Taxonomy([rule("r", "economic_domain", "analyst", "analyst10")])
        def member(category):
            source = {**ev, "category_id": category}
            key = KnowledgeKey.from_evidence(source, "category_taxonomy", "default")
            return classified_profiles(key, source, tax, tax.classify(rows), rows)["dataset_members"][0]
        first, second = member("analyst"), member("fundamental")
        self.assertEqual(first["profile_id"], second["profile_id"])
        self.assertEqual(first["profile_id"], self.build()["dataset_profile"]["profile_id"])
        self.assertNotEqual(first["version"], second["version"])
        other_tax = Taxonomy([rule("r", "economic_domain", "new_label", "analyst10")])
        key = KnowledgeKey.from_evidence(ev, "category_taxonomy", "default")
        updated = classified_profiles(key, ev, other_tax, other_tax.classify(rows), rows)
        self.assertNotEqual(first["version"], updated["dataset_members"][0]["version"])

    def test_publication_query_refresh_and_legacy_projection(self):
        self.fields[:]=[{"type":"MATRIX",**r,"dataset":{"id":"demo"}} for r in self.rows]
        self.seed()
        repository=self.directory()
        source=self.partition()
        self.rows,self.ev=source["rows"],source["evidence"]
        self.key=KnowledgeKey.from_evidence(self.ev,"dataset_taxonomy","default")
        self.discovery["catalog_sha256"]=self.ev["sha256"]
        legacy = {"specification": self.tax.specification(), "classification": self.tax.classify(self.rows),
                  "member_inputs": self.tax.member_inputs(self.rows), "discovery": self.discovery}
        old = repository.publish(self.key, proposal(self.key, self.ev, legacy, "fixture"), expected=None)
        partition = {"evidence": self.ev, "snapshot_sha256": self.ev["sha256"], "rows": self.rows}
        query = TaxonomyQuery(repository)
        self.assertEqual(query.read(partition, "dataset_taxonomy")["classified_profiles"], self.build())
        legacy_projection = self.build()
        legacy_projection.pop("field_members")
        legacy["classified_profiles"] = legacy_projection
        legacy_receipt = repository.publish(self.key, proposal(self.key, self.ev, legacy, "fixture"),
                                            expected=old["sha256"])
        self.assertEqual(legacy_receipt["status"], "PUBLISHED")
        relations = self.admin.execute(
            """SELECT r.family_id,r.member_id FROM ar.profile_relation r
               JOIN ar.data_profile p USING(account_id,profile_id)
               WHERE r.account_id=%s AND p.profile_sha=%s AND r.relation='family_member'""",
            (self.account, legacy_receipt["sha256"]),
        ).fetchall()
        earnings, revision = (f["family_id"] for f in legacy_projection["field_families"])
        self.assertCountEqual(relations, [
            (earnings, "eps_mean"), (earnings, "eps_revision"),
            (revision, "eps_revision"), (revision, "revenue_revision"),
        ])
        self.assertEqual(query.read(partition, "dataset_taxonomy")["classified_profiles"], self.build())
        published = publish_classification(repository, self.key, self.ev, self.tax, self.rows,
                                           "fixture", legacy_receipt["sha256"], discovery=self.discovery)
        self.assertEqual(published["status"], "PUBLISHED")
        self.assertEqual(query.read(partition, "dataset_taxonomy")["classified_profiles"], self.build())
        self.fields.append(dict(id="eps_future",type="MATRIX",dataset={"id":"demo"}))
        self.refresh(FIELDS)
        new=self.partition()
        ev,rows=new["evidence"],new["rows"]
        current = {"evidence": ev, "snapshot_sha256": ev["sha256"], "rows": rows}
        self.assertEqual(query.read(current, "dataset_taxonomy")["taxonomy_status"], "STALE")
        updated = TaxonomyRefresh(repository, repository).refresh(
            current, "dataset_taxonomy", expected=published["sha256"], producer="refresh")
        self.assertEqual(updated["status"], "PUBLISHED")
        result = query.read(current, "dataset_taxonomy")["classified_profiles"]
        self.assertEqual(result["dataset_profile"]["family_member_count"], 4)
        self.assertEqual(result["semantic_status"], "STALE")
        self.assertEqual(result["field_families"][0]["semantic_claims"], [])
        self.assertEqual(TaxonomyRefresh(repository, repository).refresh(
            current, "dataset_taxonomy", expected=published["sha256"], producer="refresh")["status"], "CONFLICT")

    def test_reject_malformed_summary(self):
        classification = self.tax.classify(self.rows)
        classification["classified_count"] = 99
        with self.assertRaises(ValueError):
            classified_profiles(self.key, self.ev, self.tax, classification, self.rows)

    def test_legacy_member_projection_is_recomputed_and_divergence_rejected(self):
        partition = {"evidence": self.ev, "snapshot_sha256": self.ev["sha256"], "rows": self.rows}
        legacy = self.build()
        legacy.pop("field_members")
        body = {"specification": self.tax.specification(), "classification": self.tax.classify(self.rows),
                "member_inputs": self.tax.member_inputs(self.rows), "discovery": self.discovery,
                "classified_profiles": legacy}
        saved = {"status": "AVAILABLE", "sha256": "e" * 64,
                 "record": proposal(self.key, self.ev, body, "fixture")}
        knowledge = type("Knowledge", (), {"latest": lambda self, key: saved})()
        self.assertEqual(TaxonomyQuery(knowledge).read(partition, "dataset_taxonomy")["classified_profiles"],
                         self.build())
        legacy["coverage"]["classified"] = 999
        self.assertEqual(TaxonomyQuery(knowledge).read(partition, "dataset_taxonomy")["taxonomy_status"],
                         "UNAVAILABLE")

    def test_member_page_filters_family_and_pins_evidence(self):
        from workbench.application.intelligence import WorkbenchIntelligence
        partition = {"evidence": self.ev, "snapshot_sha256": self.ev["sha256"], "rows": self.rows,
                     "scope": self.key.scope}
        body = {"specification": self.tax.specification(), "classification": self.tax.classify(self.rows),
                "member_inputs": self.tax.member_inputs(self.rows), "discovery": self.discovery}
        saved = {"status": "AVAILABLE", "sha256": "e" * 64,
                 "record": proposal(self.key, self.ev, body, "fixture")}
        app = WorkbenchIntelligence.__new__(WorkbenchIntelligence)
        app.catalog = SimpleNamespace(field_partition=lambda **kwargs: partition)
        app.repository = SimpleNamespace(latest=lambda key: saved)
        app.field_semantics = SimpleNamespace(read=lambda source, rows: [
            {**row, "semantic_status": "NOT_FOUND", "semantic_claims": [],
             "semantic_observations_status": "UNKNOWN"} for row in rows])
        params = {**self.key.scope, "dataset_id": self.key.dataset_id, "page_size": 1,
                  "axis": "field_family", "label": "earnings"}
        first = app.field_member_page(**params)
        self.assertEqual(first["total"], 2)
        self.assertEqual(first["items"][0]["classification_status"], "PROPOSED")
        self.assertEqual(first["items"][0]["semantic_status"], "NOT_FOUND")
        second = app.field_member_page(**params, page=2, version=first["version"])
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])
        with self.assertRaises(ValueError):
            app.field_member_page(**params, page=2, version="f" * 64)
