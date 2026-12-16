import unittest
from alpha_research.domain.field_filters import FieldFilters, field_filter_metadata


class FieldFilterTests(unittest.TestCase):
    def test_zero_unknown_flags_dates_and_bounds(self):
        row = {"id": "x", "type": "MATRIX", "coverage": 0, "dateCoverage": 0.9,
               "alphaCount": 0, "theme": False, "underutilized": True, "dateAdded": "2026-01-01T12:00:00Z"}
        self.assertTrue(FieldFilters(filters={"coverage_max": "0", "alpha_count_max": "0"}).matches(row))
        self.assertTrue(FieldFilters(filters={"date_coverage_min": "90", "underutilized": "1", "date_added_to": "2026-01-01"}).matches(row))
        self.assertFalse(FieldFilters(filters={"theme": "1"}).matches(row))
        self.assertFalse(FieldFilters(filters={"alpha_count_max": "0"}).matches({"id": "unknown"}))
        self.assertIsNone(field_filter_metadata({"theme": True, "isTheme": False})["theme"])
        for invalid in ({"coverage_min":"101"}, {"coverage_min":"NaN"}, {"alpha_count_min":"1.5"}, {"alpha_count_min":"-1"}, {"date_added_from":"2026-02-30"}, {"theme":"maybe"}, {"coverage_min":"90","coverage_max":"80"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                FieldFilters(filters=invalid)
