"""Architecture checks for the Workbench module boundaries."""
from pathlib import Path
import unittest


class WorkbenchArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(__file__).resolve().parents[1]
        self.workbench = self.project / "workbench"

    def test_server_is_a_composition_root(self):
        source = (self.workbench / "serve.py").read_text(encoding="utf-8")
        self.assertLessEqual(len(source.splitlines()), 120)
        self.assertTrue((self.workbench / "http" / "handler.py").is_file())

    def test_workbench_modules_are_grouped_by_responsibility(self):
        expected = (
            "api/requests.py",
            "persistence/records.py",
            "persistence/launches.py",
            "http/handler.py",
            "tasks/manager.py",
            "platform/catalog.py",
            "platform/models.py",
            "platform/recovery.py",
            "process/child.py",
        )
        for relative in expected:
            self.assertTrue((self.workbench / relative).is_file(), relative)
        for legacy in (
                "parallel_tasks.py", "platform_catalog.py", "runtime_models.py",
                "runtime_recovery.py", "child_process.py"):
            self.assertFalse((self.workbench / legacy).exists(), legacy)

    def test_task_manager_does_not_depend_on_http_entrypoints(self):
        source = (self.workbench / "tasks" / "manager.py").read_text(encoding="utf-8")
        self.assertIn("class ResearchTaskManager:", source)
        self.assertNotIn("workbench.serve", source)
        self.assertNotIn("workbench.http", source)


if __name__ == "__main__":
    unittest.main()
