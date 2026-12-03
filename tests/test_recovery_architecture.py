"""Architecture checks for the unified fail-closed recovery coordinator."""
from pathlib import Path
import unittest


class RecoveryArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.package = (Path(__file__).resolve().parents[1] /
                        "alpha_research" / "orchestration" / "recovery")

    def test_recovery_is_a_composition_package(self):
        self.assertTrue(self.package.is_dir())
        self.assertFalse(self.package.parent.joinpath("recovery.py").exists())
        composition = (self.package / "workflow.py").read_text(encoding="utf-8")
        self.assertIn("class RecoveryCoordinator:", composition)
        for module in ("contracts.py", "inspection.py", "workflow.py", "task.py",
            "repository.py",
            "iteration.py",
            "disposition.py",):
            self.assertTrue((self.package / module).is_file(), module)

    def test_recovery_capabilities_are_separated(self):
        inspection = (self.package / "inspection.py").read_text(encoding="utf-8")
        workflow = (self.package / "workflow.py").read_text(encoding="utf-8")
        task = (self.package / "task.py").read_text(encoding="utf-8")
        self.assertIn("class RecoveryInspector", inspection)
        self.assertIn("class RecoveryCoordinator", workflow)
        self.assertIn("class TaskRecoveryService", task)
        self.assertNotIn("Mixin",
                      (self.package / "__init__.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
