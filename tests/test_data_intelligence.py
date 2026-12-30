"""Offline data cognition contracts without a Research Agent."""
from types import SimpleNamespace
import unittest

from alpha_research.data_intelligence import DataIntelligence
from alpha_research.knowledge.taxonomy import Taxonomy


def rule(rule_id, axis, label, matcher, value, attribute="id"):
    return {"id": rule_id, "axis": axis, "label": label, "attribute": attribute,
            "matcher": matcher, "value": value, "source_ref": "fixture",
            "source_sha256": "a" * 64}


class TaxonomyTests(unittest.TestCase):
    def test_multiaxis_unique_coverage_and_unknown(self):
        rules = [rule("r1", "object", "EPS", "token", "eps"),
                 rule("r2", "information", "Revision", "token", "revision"),
                 rule("r3", "object", "EPS", "prefix", "eps_")]
        taxonomy = Taxonomy(rules)
        result = taxonomy.classify([{"id": "eps_revision_q1"}, {"id": "unmatched"}])
        self.assertEqual(result["scanned_count"], 2)
        self.assertEqual(result["classified_count"], 1)
        self.assertEqual(result["unclassified_ids"], ["unmatched"])
        groups = {(r["axis"], r["label"]): r["count"] for r in result["groups"]}
        self.assertEqual(groups, {("object", "EPS"): 1, ("information", "Revision"): 1})
        self.assertEqual(result["evidence_kind"], "SEMANTIC_INFERRED")
        self.assertEqual(taxonomy.version, Taxonomy(list(reversed(rules))).version)

    def test_exclusive_axis_conflicts_are_retained(self):
        taxonomy = Taxonomy([rule("r1", "kind", "A", "token", "a"),
                             rule("r2", "kind", "B", "token", "b")],
                            exclusive_axes=["kind"])
        result = taxonomy.classify([{"id": "a_b"}])
        self.assertEqual(result["conflicts"], [{"id": "a_b", "axis": "kind", "labels": ["A", "B"]}])
        self.assertEqual(len(result["assignments"]["a_b"]), 2)

    def test_reject_unknown_matchers_and_duplicate_rules(self):
        with self.assertRaises(ValueError):
            Taxonomy([rule("x", "axis", "label", "eval", "print(1)")])
        with self.assertRaises(ValueError):
            Taxonomy([rule("x", "axis", "label", "exact", "a")] * 2)
        with self.assertRaises(ValueError):
            Taxonomy([]).classify([{"id": "a"}, {"id": "a"}])


class StructuralProfileTests(unittest.TestCase):
    def setUp(self):
        self.scope = {"region": "USA", "delay": 0, "universe": "TOP3000"}
        self.datasets = [{"id": "d1", "name": "First", "categories": ["analyst"], "field_count": 5},
                         {"id": "d2", "name": "Second", "categories": ["analyst"], "field_count": None},
                         {"id": "d3", "name": "Third", "categories": [], "field_count": 3}]
        self.categories = [{"id": "analyst", "name": "Analyst"}]
        self.calls = []
        self.service = DataIntelligence(SimpleNamespace(datasets=self.catalog),
                                        SimpleNamespace(field_partition=self.partition))

    def catalog(self, region, delay, universe, refresh=False):
        self.calls.append(("datasets", region, delay, universe, refresh))
        return {"datasets": self.datasets, "categories": self.categories, "complete": True,
                "uncategorized_count": 1, "source": "BRAIN", "observed_at": "fixture",
                "cache_status": "research_snapshot"}

    def partition(self, **params):
        self.calls.append(("partition", params["dataset_id"]))
        return {"dataset": self.datasets[0], "datasets": self.datasets,
                "categories": self.categories, "scope": self.scope,
                "rows": [{"id": "eps_revision", "type": "MATRIX"},
                         {"id": "eps_mean", "type": "VECTOR"},
                         {"id": "unknown"}],
                "snapshot_sha256": "b" * 64, "observed_at": "fixture",
                "cache_status": "research_snapshot"}

    def test_category_is_platform_only_and_preserves_unknown_count(self):
        result = self.service.categories(**self.scope)
        self.assertEqual(result["unique_dataset_count"], 3)
        self.assertEqual(result["uncategorized_count"], 1)
        row = result["items"][0]
        self.assertEqual(row["dataset_count"], 2)
        self.assertIsNone(row["reported_field_count_sum"])
        self.assertEqual(row["field_count_reported_datasets"], 1)
        self.assertEqual(row["taxonomy_status"], "NOT_FOUND")
        self.assertEqual(len(self.calls), 1)

    def test_category_research_taxonomy_does_not_replace_platform_membership(self):
        taxonomy = Taxonomy([rule("r1", "theme", "First dataset", "exact", "First", "name")])
        result = self.service.categories(**self.scope, taxonomy=taxonomy)
        row = result["items"][0]
        self.assertEqual(row["dataset_count"], 2)
        self.assertEqual(row["evidence_kind"], "PLATFORM")
        self.assertEqual(row["research_classification"]["classified_count"], 1)
        self.assertEqual(row["research_classification"]["unclassified_ids"], ["d2"])
        self.assertEqual(row["taxonomy_status"], "PROPOSED")

    def test_missing_or_unreadable_scope_evidence_preserves_native_categories(self):
        from unittest.mock import Mock
        directory = {**self.catalog(**self.scope), "snapshot_sha256": "b" * 64}
        platform = Mock()
        platform.datasets.return_value = directory
        knowledge = Mock()
        service = DataIntelligence(platform, platform, knowledge, scope_datasets=platform)
        directory["complete"] = False
        result = service.categories(**self.scope)
        self.assertEqual(result["scope_dataset_taxonomy"]["status"], "INCOMPLETE")
        platform.scope_dataset_partition.assert_not_called()
        directory["complete"] = True
        platform.scope_dataset_partition.side_effect = OSError("unreadable")
        result = service.categories(**self.scope, refresh=True)
        platform.scope_dataset_partition.assert_called_once_with(**self.scope, pinned="b" * 64)
        self.assertEqual(result["scope_dataset_taxonomy"]["status"], "UNAVAILABLE")
        self.assertIsNone(result["scope_dataset_taxonomy"]["coverage"])
        self.assertEqual(result["items"][0]["dataset_count"], 2)
        self.assertEqual(result["uncategorized_count"], 1)
        knowledge.latest.assert_not_called()

    def test_dataset_profiles_use_exact_partition_not_directory_count(self):
        result = self.service.dataset(**self.scope, dataset_id="d1")
        self.assertEqual(result["scanned_field_count"], 3)
        self.assertEqual(result["dataset"]["field_count"], 5)
        self.assertEqual(result["snapshot_sha256"], "b" * 64)
        self.assertEqual({r["type"]: r["count"] for r in result["storage_type_groups"]},
                         {"MATRIX": 1, "VECTOR": 1, "UNKNOWN": 1})
        self.assertIsNone(result["research_classification"])
        self.assertEqual(result["taxonomy_status"], "NOT_FOUND")
        taxonomy = Taxonomy([rule("eps", "object", "EPS", "token", "eps")])
        enriched = self.service.dataset(**self.scope, dataset_id="d1", taxonomy=taxonomy)
        self.assertEqual(enriched["research_classification"]["classified_count"], 2)
        self.assertEqual(enriched["taxonomy_status"], "PROPOSED")

    def test_semantic_coverage_counts_exact_catalog_members_without_claiming_observation(self):
        seen = []
        def read(partition, fields):
            seen.extend(fields)
            return [{**field, "semantic_status": status} for field, status in zip(fields,
                    ("PROPOSED", "STALE", "NOT_FOUND"))]
        service = DataIntelligence(SimpleNamespace(datasets=self.catalog),
            SimpleNamespace(field_partition=self.partition), field_semantics=SimpleNamespace(read=read),
            dataset_semantics=SimpleNamespace(read=lambda partition: {
                "status": "PROPOSED", "sha256": "e" * 64, "claims": [],
                "observations_status": "UNKNOWN"}))
        result = service.dataset(**self.scope, dataset_id="d1")
        self.assertEqual(result["field_semantic_coverage"], {
            "total": 3, "proposed": 1, "missing": 1, "unknown": 0, "stale": 1, "unavailable": 0,
            "catalog_sha256": "b" * 64})
        self.assertEqual([field["id"] for field in seen], ["eps_revision", "eps_mean", "unknown"])
        self.assertTrue(all(len(field["definition_sha256"]) == 64 for field in seen))
        self.assertEqual(result["individual_dataset_semantics"]["status"], "PROPOSED")
        self.assertEqual(result["profile_build_plan"]["target_count"], 3)
        self.assertEqual(result["profile_build_plan"]["pending_model_fields"], 0)
        self.assertEqual(result["profile_build_plan"]["pending_definition_unknown"], 2)
        self.assertEqual(result["profile_build_plan"]["model_call_upper_bound"], 1)


if __name__ == "__main__":
    unittest.main()
