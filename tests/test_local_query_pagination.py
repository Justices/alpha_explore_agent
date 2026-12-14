import unittest
from unittest.mock import Mock

from alpha_research.application.queries.pagination import page_rows
from alpha_research.application.queries.service import QueryService


class LocalQueryPaginationTest(unittest.TestCase):
    def test_bounds_and_empty_page(self):
        for count in (0, 1, 19, 20, 21, 100, 101):
            rows = list(range(count))
            pages = max(1, (count + 19) // 20)
            actual = [item for p in range(1, pages + 1)
                      for item in page_rows(rows, page=p)["items"]]
            self.assertEqual(actual, rows)
            self.assertEqual(page_rows(rows, page=999)["page"], pages)
        for page, size in ((0, 20), (True, 20), (1, 0), (1, 101), (1, True)):
            with self.assertRaises(ValueError):
                page_rows([], page=page, page_size=size)

    def test_launch_history_reads_beyond_legacy_window_and_filters_first(self):
        service = QueryService(root=".")
        rows = [{"launch_id": f"{i:032x}", "workflow": "regular",
                 "status": "exited" if i < 80 else "running"} for i in range(101)]
        service.launches = Mock(return_value=rows)
        last = service.launch_history(page=6, page_size=20)
        self.assertEqual(last["total"], 101)
        self.assertEqual(last["items"], rows[100:])
        service.launches.assert_called_with(active=(), limit=None)
        filtered = service.launch_history(page=2, q="running")
        self.assertEqual(filtered["total"], 21)
        self.assertEqual(filtered["items"], rows[100:])


    def test_task_page_enriches_only_selected_rows_and_keeps_capacity_global(self):
        tasks = Mock()
        rows = [{"task_id": f"task-{i:03d}", "created_at": f"{i:03d}",
                 "workflow": "regular", "status": "exited"} for i in range(41)]
        tasks.list.return_value = rows
        service = QueryService(root=".", tasks=tasks)
        service.observed_task = Mock(side_effect=lambda row, active: dict(row))
        service.expression_queue = Mock(return_value={})
        service.native_simulations = Mock(return_value={})
        page = service.task_list({"active": (), "waiting": (), "paused": False},
                                 page=3, page_size=20, direction="asc")
        self.assertEqual(page["total"], 41)
        self.assertEqual([row["task_id"] for row in page["items"]], ["task-040"])
        service.expression_queue.assert_called_once_with("task-040")
        self.assertEqual(page["scheduler"]["limit"], 8)


    def test_search_filters_before_telemetry(self):
        tasks = Mock()
        tasks.list.return_value = [
            {"task_id": f"task-{i:03d}", "created_at": f"{i:03d}",
             "workflow": "regular" if i % 2 == 0 else "super", "status": "exited"}
            for i in range(42)
        ]
        service = QueryService(root=".", tasks=tasks)
        service.observed_task = Mock(side_effect=lambda row, active: dict(row))
        service.expression_queue = Mock(return_value={})
        service.native_simulations = Mock(return_value={})
        page = service.task_list({"active": (), "waiting": (), "paused": False},
                                 page=2, page_size=20, q="SUPER", direction="asc")
        self.assertEqual(page["total"], 21)
        self.assertEqual([row["task_id"] for row in page["items"]], ["task-041"])
        service.expression_queue.assert_called_once_with("task-041")
