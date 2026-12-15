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
        for module in (
            "aggregate.py",
            "preparation.py",
            "proposals.py",
            "run.py",
            "workflow.py",
        ):
            self.assertTrue((self.package / module).is_file(), module)
        workflow = (self.package / "workflow.py").read_text(encoding="utf-8")
        run = (self.package / "run.py").read_text(encoding="utf-8")
        preparation = (self.package / "preparation.py").read_text(encoding="utf-8")
        self.assertIn("self.scope_resolver.prepare(", run)
        self.assertIn("class SuperRunRunner:", run)
        self.assertIn("class SuperScopeResolver:", preparation)
        self.assertLessEqual(len(workflow.splitlines()), 360)

    def test_workflow_uses_feedback_contracts_without_reverse_dependency(self):
        workflow = (self.package / "proposals.py").read_text(encoding="utf-8")
        self.assertIn(
            "self.history.super_findings(", workflow
        )
        for path in (self.package / "preparation.py",
                     self.package.parents[1] / "knowledge" / "history.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.workflows.super_alpha.run", source)


if __name__ == "__main__":
    unittest.main()
