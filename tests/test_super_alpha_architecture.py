"""Architecture checks for native Super scope preparation and research execution."""
from pathlib import Path
import unittest


class SuperAlphaArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.package = (Path(__file__).resolve().parents[1] /
                        "alpha_research" / "workflows" / "super_alpha")

    def test_scope_preparation_is_separate_from_model_research(self):
        for module in ("contracts.py", "preparation.py", "workflow.py"):
            self.assertTrue((self.package / module).is_file(), module)
        workflow = (self.package / "workflow.py").read_text(encoding="utf-8")
        preparation = (self.package / "preparation.py").read_text(encoding="utf-8")
        self.assertIn("from alpha_research.workflows.super_alpha.preparation import prepare_super_run",
                      workflow)
        self.assertNotIn("def prepare_super_run(", workflow)
        self.assertIn("def prepare_super_run(", preparation)
        self.assertLessEqual(len(workflow.splitlines()), 360)

    def test_workflow_uses_feedback_contracts_without_reverse_dependency(self):
        workflow = (self.package / "workflow.py").read_text(encoding="utf-8")
        self.assertIn("from alpha_research.workflows.super_alpha.contracts import", workflow)
        for module in ("preparation.py", "contracts.py"):
            source = (self.package / module).read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.workflows.super_alpha.workflow", source)


if __name__ == "__main__":
    unittest.main()
