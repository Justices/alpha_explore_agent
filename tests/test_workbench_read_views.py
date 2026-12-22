"""Workbench paging is bound to one database, account and task."""

from contextlib import closing
from uuid import uuid4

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
        self.assertTrue(first["more"])
        self.assertFalse(second["more"])
        rows = first["rows"] + second["rows"]
        self.assertEqual({row["task"] for row in rows}, original)
        self.assertTrue(all(row["identity"] == row["task"] for row in rows))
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
        fields = self.seed()
        batches = {}
        for index in range(2):
            self.lease = uuid4()
            task, grant = self.start()
            self.schedule.freeze_scope(grant)
            batch_id = f"batch-{index}"
            position = self.schedule.reserve(grant, batch_id=batch_id)
            self.dispatch(
                grant, position, fields,
                dispatch_id=f"dispatch-{index}", case_key=f"case-{index}", platform_run_id=f"run-{index}",
            )
            batches[task["task_id"]] = batch_id

        all_events = self.app.report({"area": "events"})["rows"]
        self.assertEqual({row["task"] for row in all_events}, set(batches))
        for task_id, batch_id in batches.items():
            with self.subTest(task=task_id):
                before = self.reader.inspect(task_id)["revision"]
                events = self.app.report({"area": "events", "task": task_id})["rows"]
                self.assertEqual({row["task"] for row in events}, {task_id})
                self.assertEqual({row["attrs"]["batch_id"] for row in events}, {batch_id})
                self.assertEqual(self.reader.inspect(task_id)["revision"], before)
