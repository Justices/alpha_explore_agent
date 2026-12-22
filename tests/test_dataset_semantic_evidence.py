"""Offline verification of exact Dataset/field description provenance."""
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from alpha_research.expressions.relationships import RELATIONSHIP_TEXT
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.semantic_evidence import (
    require_source_descriptions,
    select_semantic_evidence,
    validate_semantic_profile,
)
from alpha_research.workflows.regular.structure_research import prepare_variants
from tests.postgresql_instance import checkpoint_evidence

DESCRIPTION = "Analyst estimates and revisions for expected earnings."
FIELDS = [
    {"id": "a", "description": "Latest mean earnings estimate", "type": "MATRIX"},
    {"id": "b", "description": "Prior mean earnings estimate", "type": "MATRIX"},
    {"id": "c", "description": "Currency code of the estimate", "type": "VECTOR"},
]


def plan_fixture():
    return {
        "relationships": [{
            "id": "revision", "anchor_field": "a", "field_ids": ["a", "b"],
            "design": "standalone", "expected_sign": "positive",
            "prediction_horizon": "20 trading days",
            "evidence_basis": "Latest versus prior estimates may indicate revision information.",
            "field_usage": {"a": "Current expectation", "b": "Prior expectation comparator"},
            **{key: "Test the forecast revision hypothesis." for key in RELATIONSHIP_TEXT},
        }],
        "unresolved": ["Currency code alone is metadata."],
        "semantic_profile": {
            "dataset": {
                "description_excerpt": "Analyst estimates and revisions",
                "interpretation": "May reflect changing earnings expectations",
                "uncertainties": ["Publication lag not specified"],
            },
            "fields": [
                {"field_id": "a", "description_excerpt": "Latest mean earnings estimate",
                 "semantic_role": "expectation", "interpretation": "Current earnings forecast",
                 "uncertainties": ["Units need confirmation"]},
                {"field_id": "b", "description_excerpt": "Prior mean earnings estimate",
                 "semantic_role": "expectation", "interpretation": "Previous earnings forecast",
                 "uncertainties": ["Forecast horizon alignment needs confirmation"]},
            ],
        },
    }


def variant():
    return {"expression": "rank(a)-rank(b)", "reason": "Compare ranked forecasts.",
            "research": {key: "Test the predeclared forecast revision hypothesis." for key in (
                "idea", "data_rationale", "operator_rationale", "field_relationship",
                "settings_rationale", "expected_behavior", "failure_criterion")}}


class DatasetSemanticEvidenceTests(unittest.TestCase):
    def context(self, root):
        return SimpleNamespace(
            batch_dir=Path(root), dataset_id="analyst", research_id="r1",
            objective="earnings revision", scope={"region": "USA", "delay": 1},
            dataset_selection={"description": DESCRIPTION}, fields=copy.deepcopy(FIELDS),
            operator_catalog=None, prior_research=[], field_research_version=3,
            research_type="REGULAR",
        )

    def test_requires_both_real_source_descriptions(self):
        with self.assertRaises(ResearchError):
            require_source_descriptions(None, FIELDS)
        with self.assertRaises(ResearchError):
            require_source_descriptions(DESCRIPTION, [{"id": "a", "description": ""}])

    def test_exact_quotes_and_every_hypothesis_field_are_bound(self):
        plan = plan_fixture()
        validate_semantic_profile(plan, DESCRIPTION, FIELDS)
        for mutate in (
            lambda p: p["semantic_profile"]["dataset"].update(description_excerpt="Invented source"),
            lambda p: p["semantic_profile"]["fields"][0].update(description_excerpt=FIELDS[1]["description"]),
            lambda p: p["semantic_profile"]["fields"].pop(),
            lambda p: p["relationships"][0]["field_usage"].pop("b"),
            lambda p: p["semantic_profile"]["fields"].append(p["semantic_profile"]["fields"][0]),
        ):
            broken = plan_fixture()
            mutate(broken)
            with self.assertRaises(ResearchError):
                validate_semantic_profile(broken, DESCRIPTION, FIELDS)

    def test_no_hypothesis_can_be_recorded_without_fabricating_field_semantics(self):
        plan = plan_fixture()
        plan["relationships"] = []
        plan["semantic_profile"]["fields"] = []
        validate_semantic_profile(plan, DESCRIPTION, FIELDS)
        self.assertEqual(select_semantic_evidence(plan, [])["fields"], [])

    def test_capture_and_recovery_use_the_original_source_descriptions(self):
        record=checkpoint_evidence(plan=plan_fixture(), fields=FIELDS, description=DESCRIPTION)
        validate_semantic_profile(record["plan"],record["description"],record["fields"])
        record["fields"][0]["description"]="changed"
        with self.assertRaises(ResearchError):validate_semantic_profile(record["plan"],record["description"],record["fields"])

    def test_legacy_frozen_v3_plan_remains_readable_without_rewriting_it(self):
        plan=plan_fixture()
        plan.pop("semantic_profile")
        saved=checkpoint_evidence(plan=plan)["plan"]
        self.assertIsNone(select_semantic_evidence(saved,["a","b"]))
        self.assertEqual(saved,plan)

    def test_expression_receives_only_its_own_source_bindings(self):
        with tempfile.TemporaryDirectory() as root:
            context = self.context(root)
            plan = plan_fixture()
            validate_semantic_profile(plan, DESCRIPTION, FIELDS)
            catalog = {f["id"]: {"type": f["type"], "dataset": "analyst"} for f in FIELDS}
            variants = prepare_variants([variant()], "a", plan, context, catalog, {"rank"}, set())
            evidence = variants[0]["research"]["relationship_evidence"]
            self.assertEqual({row["field_id"] for row in evidence["semantic_evidence"]["fields"]}, {"a", "b"})
            self.assertEqual(evidence["field_usage"], plan["relationships"][0]["field_usage"])


