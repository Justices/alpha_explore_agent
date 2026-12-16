import unittest
from alpha_research.domain.field_filters import FieldFilters, field_filter_metadata, field_catalog_metadata


class FieldFilterTests(unittest.TestCase):
    def test_zero_unknown_flags_dates_and_bounds(self):
        row = {"id": "x", "type": "MATRIX", "coverage": 0, "dateCoverage": 0.9,
               "alphaCount": 0, "theme": False, "underutilized": True, "dateCreated": "2026-01-01T05:00:00Z"}
        self.assertTrue(FieldFilters(filters={"coverage_max": "0", "alpha_count_max": "0"}).matches(row))
        self.assertTrue(FieldFilters(filters={"date_coverage_min": "90", "underutilized": "1", "date_created_to": "2026-01-01"}).matches(row))
        self.assertFalse(FieldFilters(filters={"theme": "1"}).matches(row))
        self.assertFalse(FieldFilters(filters={"alpha_count_max": "0"}).matches({"id": "unknown"}))
        self.assertIsNone(field_filter_metadata({"theme": True, "isTheme": False})["theme"])
        for invalid in ({"coverage_min":"101"}, {"coverage_min":"NaN"}, {"alpha_count_min":"1.5"}, {"alpha_count_min":"-1"}, {"date_created_from":"2026-02-30"}, {"theme":"maybe"}, {"coverage_min":"90","coverage_max":"80"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                FieldFilters(filters=invalid)

    def test_observed_platform_date_created_boundaries(self):
        criteria = {"date_created_from": "2026-11-16", "date_created_to": "2026-11-18"}
        predicate = FieldFilters(filters=criteria)
        self.assertEqual(predicate.criteria["date_created_from"], "2026-11-16T05:00:00+00:00")
        self.assertTrue(predicate.matches({"id":"x", "dateCreated":"2026-11-16T00:00:00-05:00"}))
        self.assertTrue(predicate.matches({"id":"x", "dateCreated":"2026-11-18T05:00:00Z"}))
        self.assertTrue(predicate.matches({"id":"x", "dateCreated":"2026-11-19T04:59:59Z"}))
        self.assertFalse(predicate.matches({"id":"x", "dateCreated":"2026-11-19T05:00:00Z"}))
        self.assertFalse(predicate.matches({"id":"x", "dateAdded":"2026-11-17T00:00:00-05:00"}))
        self.assertEqual(predicate.missing_metadata([{"id":"x"}, {"id":"y", "dateCreated":"2026-11-17T00:00:00-05:00"}]), {"date_created":1})
        summer = FieldFilters(filters={"date_created_from":"2026-07-01"})
        self.assertEqual(summer.criteria["date_created_from"], "2026-07-01T04:00:00+00:00")
        explicit = FieldFilters(filters={"date_created_from":"2026-11-16T00:00:00-05:00"})
        self.assertEqual(explicit.criteria["date_created_from"], predicate.criteria["date_created_from"])

    def test_platform_parameter_mapping_matches_observed_api(self):
        predicate = FieldFilters(q="mdl109_bookp", field_type="MATRIX", filters={
            "alpha_count_min":"2", "alpha_count_max":"5", "coverage_min":"80",
            "coverage_max":"100", "date_coverage_min":"10", "date_coverage_max":"60",
            "date_created_from":"2026-11-16", "date_created_to":"2026-11-18",
            "theme":"1", "underutilized":"1"})
        self.assertEqual(predicate.platform_parameters(), {
            "search":"mdl109_bookp", "type":"MATRIX", "alphaCount>":2, "alphaCount<":5,
            "coverage>":.8, "coverage<":1.0, "dateCoverage>":.1, "dateCoverage<":.6,
            "dateCreated>":"2026-11-16T00:00:00-05:00",
            "dateCreated<":"2026-11-19T00:00:00-05:00", "theme":"true", "underutilized":"true"})

    def test_actual_platform_row_contract(self):
        row = {"id": "annual_avg_shares_outstanding",
               "description": "Average shares outstanding for the most recent fiscal year",
               "dataset": {"id": "fundamental17", "name": "Direct Fundamental Data"},
               "category": {"id": "fundamental", "name": "Fundamental"},
               "subcategory": {"id": "fundamental-fundamental-data", "name": "Fundamental Data"},
               "region": "GBR", "delay": 1, "universe": "TOP700", "type": "MATRIX",
               "dateCoverage": 1.0, "coverage": 0.0, "userCount": 81, "alphaCount": 97,
               "pyramidMultiplier": 1.5, "themes": [], "dateCreated": "2026-07-01",
               "underutilized": False}
        projected = field_catalog_metadata(row)
        self.assertEqual(projected["date_created"], "2026-07-01")
        self.assertEqual(projected["themes"], [])
        self.assertIs(projected["theme"], False)
        self.assertIs(projected["underutilized"], False)
        self.assertEqual(projected["user_count"], 81)
        self.assertEqual(projected["alpha_count"], 97)
        self.assertEqual(projected["pyramid_multiplier"], 1.5)
        self.assertEqual(projected["category"], row["category"])
        self.assertEqual(projected["subcategory"], row["subcategory"])
        self.assertEqual(projected["dataset"], row["dataset"])
        self.assertTrue(FieldFilters(filters={"date_created_from": "2026-07-01",
                                               "date_created_to": "2026-07-01"}).matches(row))
        self.assertFalse(FieldFilters(filters={"date_created_from": "2026-07-02"}).matches(row))
        self.assertFalse(FieldFilters(filters={"theme": "1"}).matches(row))
        self.assertTrue(FieldFilters(filters={"theme": "1"}).matches({**row,"themes":[{"id":"sample","name":"Sample"}]}))
        self.assertIsNone(field_filter_metadata({"themes": None})["theme"])
        self.assertIsNone(field_filter_metadata({"themes": [False]})["theme"])
        self.assertEqual(FieldFilters(filters={"date_added_from":"2026-07-01"}).criteria,
                         FieldFilters(filters={"date_created_from":"2026-07-01"}).criteria)
        with self.assertRaises(ValueError):
            FieldFilters(filters={"date_added_from":"2026-07-01","date_created_from":"2026-07-02"})
