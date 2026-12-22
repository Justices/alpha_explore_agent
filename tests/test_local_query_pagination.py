"""Local pagination preserves page boundaries including empty data."""

import unittest
from alpha_research.application.queries.pagination import page_rows


class LocalQueryPaginationTest(unittest.TestCase):
    def test_bounds_and_empty_page(self):
        for count in (0, 1, 19, 20, 21, 100, 101):
            rows = list(range(count))
            pages = max(1, (count + 19) // 20)
            actual = [item for p in range(1, pages + 1) for item in page_rows(rows, page=p)["items"]]
            self.assertEqual(actual, rows)
            self.assertEqual(page_rows(rows, page=999)["page"], pages)
        for page, size in ((0, 20), (True, 20), (1, 0), (1, 101), (1, True)):
            with self.assertRaises(ValueError):
                page_rows([], page=page, page_size=size)
