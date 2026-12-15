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
        for module in (
            "contracts.py",
            "source.py",
            "branch.py",
            "planner.py",
            "run.py",
            "workflow.py",
        ):
            self.assertTrue((self.package / module).is_file(), module)
        workflow = (self.package / "run.py").read_text(encoding="utf-8")
        self.assertIn(
            "from alpha_research.workflows.optimization.contracts import", workflow
        )
        self.assertIn("self.sources.resolve(", workflow)
        self.assertIn("self.branches.create(", workflow)
        self.assertNotIn("def prepare_source(", workflow)
        self.assertNotIn("def create_branch(", workflow)
        self.assertLessEqual(len(workflow.splitlines()), 450)

    def test_source_and_branch_modules_own_their_lifecycle(self):
        source = (self.package / "source.py").read_text(encoding="utf-8")
        branch = (self.package / "branch.py").read_text(encoding="utf-8")
        self.assertIn("class SourceSnapshotService:", source)
        self.assertIn("class BranchFactory:", branch)
        self.assertNotIn("run_optimization(", source)
        self.assertNotIn("run_optimization(", branch)


if __name__ == "__main__":
    unittest.main()
