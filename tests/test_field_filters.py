import unittest
from alpha_research.domain.field_filters import FieldFilters, field_filter_metadata


class FieldFilterTests(unittest.TestCase):
    def test_zero_unknown_flags_dates_and_bounds(self):
        row = {"id": "x", "type": "MATRIX", "coverage": 0, "dateCoverage": 0.9,
               "alphaCount": 0, "theme": False, "underutilized": True, "dateCreated": "2026-01-01T05:00:00Z"}
        self.assertTrue(FieldFilters(filters={"coverage_max": "0", "alpha_count_max": "0"}).matches(row))
        self.assertTrue(FieldFilters(filters={"date_coverage_min": "90", "underutilized": "1", "date_added_to": "2026-01-01"}).matches(row))
        self.assertFalse(FieldFilters(filters={"theme": "1"}).matches(row))
        self.assertFalse(FieldFilters(filters={"alpha_count_max": "0"}).matches({"id": "unknown"}))
        self.assertIsNone(field_filter_metadata({"theme": True, "isTheme": False})["theme"])
        for invalid in ({"coverage_min":"101"}, {"coverage_min":"NaN"}, {"alpha_count_min":"1.5"}, {"alpha_count_min":"-1"}, {"date_added_from":"2026-02-30"}, {"theme":"maybe"}, {"coverage_min":"90","coverage_max":"80"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                FieldFilters(filters=invalid)

    def test_observed_platform_date_created_boundaries(self):
        criteria = {"date_added_from": "2026-11-16", "date_added_to": "2026-11-18"}
        predicate = FieldFilters(filters=criteria)
        self.assertEqual(predicate.criteria["date_added_from"], "2026-11-16T05:00:00+00:00")
        self.assertTrue(predicate.matches({"id":"x", "dateCreated":"2026-11-16T00:00:00-05:00"}))
        self.assertTrue(predicate.matches({"id":"x", "dateCreated":"2026-11-18T05:00:00Z"}))
        self.assertTrue(predicate.matches({"id":"x", "dateCreated":"2026-11-19T04:59:59Z"}))
        self.assertFalse(predicate.matches({"id":"x", "dateCreated":"2026-11-19T05:00:00Z"}))
        self.assertFalse(predicate.matches({"id":"x", "dateAdded":"2026-11-17T00:00:00-05:00"}))
        self.assertEqual(predicate.missing_metadata([{"id":"x"}, {"id":"y", "dateCreated":"2026-11-17T00:00:00-05:00"}]), {"date_added":1})
        summer = FieldFilters(filters={"date_added_from":"2026-07-01"})
        self.assertEqual(summer.criteria["date_added_from"], "2026-07-01T04:00:00+00:00")
        explicit = FieldFilters(filters={"date_added_from":"2026-11-16T00:00:00-05:00"})
        self.assertEqual(explicit.criteria["date_added_from"], predicate.criteria["date_added_from"])

    def test_platform_parameter_mapping_matches_observed_api(self):
        predicate = FieldFilters(q="mdl109_bookp", field_type="MATRIX", filters={
            "alpha_count_min":"2", "alpha_count_max":"5", "coverage_min":"80",
            "coverage_max":"100", "date_coverage_min":"10", "date_coverage_max":"60",
            "date_added_from":"2026-11-16", "date_added_to":"2026-11-18",
            "theme":"1", "underutilized":"1"})
        self.assertEqual(predicate.platform_parameters(), {
            "search":"mdl109_bookp", "type":"MATRIX", "alphaCount>":2, "alphaCount<":5,
            "coverage>":.8, "coverage<":1.0, "dateCoverage>":.1, "dateCoverage<":.6,
            "dateCreated>":"2026-11-16T00:00:00-05:00",
            "dateCreated<":"2026-11-19T00:00:00-05:00", "theme":"true", "underutilized":"true"})
