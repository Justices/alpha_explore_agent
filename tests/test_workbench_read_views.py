"""Workbench paging is bound to one database, account and task."""

from contextlib import closing
from tests.database_case import DatabaseCase
from workbench.application.database import DatabaseWorkbench


class WorkbenchReadTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        self.app = self.enterContext(closing(DatabaseWorkbench(self.env)))

    def test_page_boundaries_preserve_identity_and_never_change_capacity(self):
        original = {self.register()["task_id"] for _ in range(3)}
        capacity = self.occupied()
        first = self.app.report({"area": "tasks", "offset": "0", "limit": "2"})
        second = self.app.report({"area": "tasks", "offset": "2", "limit": "2"})
        self.assertEqual((len(first["rows"]), len(second["rows"])), (2, 1))
        self.assertEqual({row["task_id"] for row in first["rows"] + second["rows"]}, original)
        self.assertFalse(self.app.report({"area": "tasks", "offset": "3"})["rows"])
        self.assertEqual(self.occupied(), capacity)
        self.assertFalse(any(first[key] for key in ("export", "manual", "cleanup")))

    def test_task_reports_reject_overflow_and_unrecognized_parameters(self):
        for params in (
            {},
            {"area": "unknown"},
            {"area": "tasks", "offset": "-1"},
            {"area": "tasks", "offset": str(2**63)},
            {"area": "tasks", "limit": "0"},
            {"area": "tasks", "limit": "101"},
            {"area": "tasks", "workspace": "external"},
        ):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.app.report(params)

    def test_event_query_only_returns_the_selected_task(self):
        task, other = self.register(), self.register()
        self.writer.rename(other, "另一任务")
        events = self.app.report({"area": "events", "task": task["task_id"]})["rows"]
        self.assertTrue(events)
        self.assertEqual({row["task_id"] for row in events}, {task["task_id"]})
        self.assertEqual(self.reader.inspect(task["task_id"])["revision"], task["revision"])
