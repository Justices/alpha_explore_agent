"""Display labels share Task CAS, never research identity or the launch command."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from alpha_research.application.service import ResearchApplication
from alpha_research.application.queries.service import QueryService
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.orchestration.tasks.supervisor import TaskSupervisor
from workbench.application.commands import WorkbenchCommands
from workbench.application.workspace import WorkbenchWorkspace


class TaskNameTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.tasks = TaskRepository(self.root)
        configuration = Mock()
        configuration.snapshot.return_value = {}
        configuration.pin.return_value = {}
        self.supervisor = TaskSupervisor(tasks=self.tasks, launcher=Mock(), configuration=configuration,
                                         recovery=Mock(), admission=Mock(), migrations=Mock())
        self.supervisor.open(background=False)
        self.addCleanup(self.supervisor.close)
        self.queries = QueryService(root=self.root, tasks=self.tasks)
        self.application = ResearchApplication(supervisor=self.supervisor, queries=self.queries,
                                               configuration=configuration, ownership=None, ownership_migration=None)
        self.workspace = WorkbenchWorkspace(root=self.root, arguments=[], project=self.root)
        self.workspace.application = self.application
        self.workspace.catalog = Mock()
        self.commands = WorkbenchCommands(self.workspace)
        self.request = {"workflow": "regular", "operation_id": "a"*32, "region": "IND",
                        "dataset_ids": ["first", "second"], "simulation_slots": 1,
                        "objective": "study margin", "lead": "one", "executor": "two"}

    def launch(self, **fields):
        with patch("workbench.application.commands.checked_selection", return_value={"lead":"one","executor":"two"}):
            code, task = self.commands.execute("/api/launch", {**self.request, **fields}, None)
        self.assertEqual(code, 202)
        return task

    def rename(self, task, name):
        request = {key: task[key] for key in ("task_id", "revision", "launch_id")}
        return self.commands.execute("/api/tasks", dict(request, action="rename", task_name=name), None)

    def test_name_is_metadata_searchable_and_reused_on_an_operation_retry(self):
        task = self.launch(task_name="  印度 · 新闻信号  ")
        self.assertEqual(task["task_name"], "印度 · 新闻信号")
        self.assertNotIn("任务", " ".join(task["args"]))
        self.assertNotIn(task["task_name"], str(self.tasks.operation(task["task_id"])["request"]))
        self.assertNotIn("task_name", self.workspace.catalog.validate_request.call_args.args[1])
        before = tuple(task["args"])
        self.assertIn("--objective=study margin", before)
        code, answer = self.rename(task, "事件研究第一轮")
        self.assertEqual(code, 200)
        self.assertNotEqual(task["revision"], answer["revision"])
        with self.assertRaisesRegex(ValueError, "状态版本"):
            self.rename(task, "stale")
        rows = self.queries.task_list({"active": (), "waiting": (), "paused": False},
                                      view="summary", q="事件研究", page=1)["items"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["task_scope"]["dataset_ids"], ["first", "second"])
        self.assertEqual(rows[0]["task_name"], "事件研究第一轮")
        same = self.launch(task_name="will not overwrite an edit")
        self.assertEqual(same["launch_id"], task["launch_id"])
        self.assertEqual(same["task_name"], "事件研究第一轮")
        self.assertEqual(tuple(same["args"]), before)
        self.assertEqual(len(self.tasks.list()), 1)
        self.supervisor.launcher.run.assert_not_called()

    def test_invalid_labels_and_cold_rename_of_an_unnamed_task(self):
        for value in ("  ", "bad\nname", "x" * 81, None, {}, 42):
            with self.assertRaises(ValueError):
                self.launch(task_name=value)
        self.assertEqual(self.tasks.list(), [])
        row = self.launch()
        self.supervisor.close()
        self.workspace.application = None
        with patch.object(self.workspace, "open", side_effect=AssertionError("must be offline")):
            for value in ("  ", "bad\tname", "x" * 81, None):
                with self.assertRaises(ValueError):
                    self.rename(row, value)
            with self.assertRaises(ValueError):
                self.rename(dict(row, launch_id="0"*32), "wrong generation")
            _, result = self.rename(row, "本地任务")
        self.assertEqual(result["task_name"], "本地任务")
        self.assertEqual(self.tasks.load(row["task_id"])["args"], row["args"])
