"""Architecture checks for the Regular ResearchAgent module boundaries."""
from pathlib import Path
import unittest


class ResearchAgentArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.regular = (Path(__file__).resolve().parents[1] /
                        "alpha_research" / "workflows" / "regular")

    def test_agent_is_a_thin_composition_root(self):
        package = self.regular / "agent"
        source = (package / "__init__.py").read_text(encoding="utf-8")
        self.assertLessEqual(len(source.splitlines()), 80)
        self.assertIn("class ResearchAgent(", source)
        self.assertFalse((self.regular / "agent.py").exists())

    def test_agent_responsibilities_are_separated(self):
        package = self.regular / "agent"
        for module in ("context.py", "batch.py", "attribution.py",
                       "recovery.py", "support.py"):
            self.assertTrue((package / module).is_file(), module)
        execution = package / "execution"
        self.assertTrue(execution.is_dir())
        self.assertFalse((package / "execution.py").exists())
        for module in ("once.py", "production.py", "case.py"):
            self.assertTrue((execution / module).is_file(), module)
        composition = (execution / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("ResearchOnceMixin", composition)
        self.assertIn("ResearchProductionMixin", composition)
        self.assertIn("ResearchCaseMixin", composition)
        for path in package.glob("*.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.workflows.regular.agent import", source, str(path))


if __name__ == "__main__":
    unittest.main()
