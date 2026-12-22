"""Regression contracts for canary recordsets review."""

from alpha_research.workflows.regular.canary import assessment as a
from alpha_research.workflows.regular.canary.service import CanaryError
from tests.canary_case import CanaryCase


class CanaryRecordsetsReviewTests(CanaryCase):
    def test_pinned_typed_coverage_and_turnover_are_not_field_coverage(self):
        coverage = a._numeric_series(
            "coverage", self.observe()["recordsets"]["coverage"]["data"], "instruments"
        )
        self.assertEqual(coverage["mean_raw"], 250)
        self.assertEqual(coverage["missing_observations"], 1)
        self.assertFalse(coverage["source_field_coverage_inferred"])
        self.record["schema"] = {
            "name": "turnover",
            "properties": [{"name": "date"}, {"name": "turnover", "type": "percent"}],
        }
        self.assertFalse(
            a._numeric_series("turnover", self.save(self.record), "turnover")["unit_converted"]
        )

    def test_unavailable_recordset_index_yields_negative_review_not_generic_block(self):
        out = self.observe(index=503)
        self.assertEqual(out["index"]["status"], "UNAVAILABLE")
        self.assertEqual(out["recordsets"], {})

    def test_empty_listed_catalog_yields_negative_review(self):
        out = self.observe(names=())
        self.assertEqual(out["index"]["status"], "AVAILABLE")
        self.assertEqual(out["recordsets"], {})

    def test_scope_and_revision_conflicts_are_explicitly_distinguished(self):
        for changes, reason in [({"settings": {}}, "scope"), ({"regular": "new"}, "expression")]:
            with self.assertRaisesRegex(CanaryError, reason):
                a._verify_alpha(self.save({**self.details, **changes}), "TESTALPHA")

    def test_missing_date_and_nonfinite_metric_cannot_be_interpreted(self):
        data = self.save(self.record)
        data["records"][0][1] = float("inf")
        self.assertEqual(
            a._numeric_series("coverage", data, "instruments")["reason"], "INVALID_METRIC_VALUE"
        )
        data["schema"]["properties"][0]["name"] = "day"
        self.assertEqual(
            a._numeric_series("coverage", data, "instruments")["reason"], "DATED_SERIES_NOT_VERIFIED"
        )

    def test_recordset_evidence_byte_change_is_rejected(self):
        before = a._fingerprint(self.save(self.record))
        self.record["records"][0][1] += 1
        self.assertNotEqual(before, a._fingerprint(self.record))

    def test_invalid_alpha_id_is_rejected_before_recordset_request(self):
        self.details["id"] = "../other"
        with self.assertRaises(CanaryError):
            self.observe()
        self.transport.request.assert_not_called()

    def test_recordset_count_must_match_returned_items(self):
        with self.assertRaises(CanaryError):
            a._listed(self.save({"count": 2, "results": []}))
