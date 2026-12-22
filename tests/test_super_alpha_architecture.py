"""Architecture checks for native Super scope preparation and research execution."""

from pathlib import Path
import unittest


class SuperAlphaArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.package = (
            Path(__file__).resolve().parents[1]
            / "alpha_research"
            / "workflows"
            / "super_alpha"
        )

    def test_scope_preparation_is_separate_from_model_research(self):
        application = self.package.parents[1] / "application"
        catalog = (application / "database_catalog.py").read_text(encoding="utf-8")
        workflow = (application / "database_research.py").read_text(encoding="utf-8")
        self.assertIn("def super_scope(", catalog)
        self.assertNotIn("decisions.decide(", catalog)
        self.assertIn("self.catalog.super_scope(", workflow)
        self.assertIn("native_proposal(", workflow)
        self.assertNotIn("BrainHttpClient", workflow)

    def test_workflow_uses_feedback_contracts_without_reverse_dependency(self):
        application = self.package.parents[1] / "application"
        workflow = (application / "database_research.py").read_text(encoding="utf-8")
        proposals = (application / "database_proposals.py").read_text(encoding="utf-8")
        self.assertIn("self.schedule.consume_advisories(", workflow)
        self.assertIn('evidence.get("advisory_feedback"', proposals)
        for path in (application / "database_catalog.py",
                     self.package.parents[1] / "state/postgresql/knowledge.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.workflows.super_alpha", source)
