"""Architecture checks for the Regular ResearchAgent module boundaries."""
from pathlib import Path
import unittest


class ResearchAgentArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.regular = (Path(__file__).resolve().parents[1] /
                        "alpha_research" / "workflows" / "regular")

    def test_agent_is_a_thin_composition_root(self):
        source = (self.regular.parents[1] / "application" / "task_composition.py").read_text(encoding="utf-8")
        self.assertIn("def database_application(", source)
        self.assertNotIn("Mixin", source)
        self.assertFalse((self.regular / "agent.py").exists())

    def test_agent_responsibilities_are_separated(self):
        application = self.regular.parents[1] / "application"
        for module in ("database_research.py", "database_execution.py", "database_proposals.py",
                       "database_catalog.py", "database_schedule.py", "database_reviews.py"):
            self.assertTrue((application / module).is_file(), module)
        self.assertTrue((self.regular / "scope_resolver.py").is_file())
        workflow = (application / "database_research.py").read_text(encoding="utf-8")
        self.assertIn("class ResearchRun:", workflow)
        self.assertNotIn("import psycopg", workflow)
        self.assertNotIn("Mixin", workflow)
        for path in self.regular.glob("*.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.workflows.regular.agent import", source, str(path))


if __name__ == "__main__":
    unittest.main()
