"""Architecture checks for the Regular ResearchAgent module boundaries."""
from pathlib import Path
import unittest


class ResearchAgentArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.regular = (Path(__file__).resolve().parents[1] /
                        "alpha_research" / "workflows" / "regular")

    def test_agent_is_a_thin_composition_root(self):
        source = (self.regular.parents[1] / "application" / "regular_composition.py").read_text(encoding="utf-8")
        self.assertIn("def build_regular_batch_runner(", source)
        self.assertNotIn("Mixin", source)
        self.assertFalse((self.regular / "agent.py").exists())

    def test_agent_responsibilities_are_separated(self):
        for module in ("batch_runner.py", "workflow.py", "preparation.py", "diagnostics.py", "proposals.py",
                       "scope_resolver.py", "attribution.py", "recovery.py", "case_runner.py"):
            self.assertTrue((self.regular / module).is_file(), module)
        workflow = (self.regular / "batch_runner.py").read_text(encoding="utf-8")
        self.assertIn("class RegularBatchRunner:", workflow)
        self.assertNotIn("Mixin", workflow)
        for path in self.regular.glob("*.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.workflows.regular.agent import", source, str(path))


if __name__ == "__main__":
    unittest.main()
