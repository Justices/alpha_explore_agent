"""Architecture checks for the Optimization source/branch/workflow boundary."""

from pathlib import Path
import unittest


class OptimizationArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.package = (
            Path(__file__).resolve().parents[1]
            / "alpha_research"
            / "workflows"
            / "optimization"
        )

    def test_workflow_is_separated_from_source_and_branch_lifecycle(self):
        for module in ("contracts.py", "source.py", "branch.py"):
            self.assertTrue((self.package / module).is_file(), module)
        application = self.package.parents[1] / "application"
        workflow = (application / "database_research.py").read_text(encoding="utf-8")
        catalog = (application / "database_catalog.py").read_text(encoding="utf-8")
        self.assertIn("validate_source_details(", catalog)
        self.assertIn("self.source()", workflow)
        self.assertIn("self.schedule.start_native(", workflow)
        self.assertIn("self.schedule.native_action(", workflow)
        self.assertNotIn("def prepare_source(", workflow)
        self.assertNotIn("def create_branch(", workflow)
        self.assertLessEqual(len(workflow.splitlines()), 450)

    def test_source_and_branch_modules_own_their_lifecycle(self):
        source = (self.package / "source.py").read_text(encoding="utf-8")
        branch = (self.package / "branch.py").read_text(encoding="utf-8")
        self.assertIn("def validate_source_details(", source)
        self.assertIn("class BranchFactory:", branch)
        self.assertNotIn("run_optimization(", source)
        self.assertNotIn("run_optimization(", branch)


if __name__ == "__main__":
    unittest.main()
