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
