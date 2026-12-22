from unittest.mock import patch

from alpha_research.workflows.regular.canary.distribution import _rows
from alpha_research.workflows.regular.canary.service import CanaryError
from tests.distribution_case import DistributionCase


class CanaryDistributionTests(DistributionCase):
    def test_no_data_has_explicit_missing_requirements_and_zero_metrics(self):
        result = self._audit()
        self.assertEqual(result["status"], "DISTRIBUTION_EVIDENCE_MISSING")
        self.assertEqual(result["computed_metrics"], None)
        self.assertCountEqual(result["missing_inputs"],
                              ["universe","signal","weights","manifest"])
        self.assertFalse(result["source_provenance_verified"])
        self.assertFalse(result["simulation_authorized"])

    def test_dated_effective_coverage_sectors_weights_and_updates(self):
        self._export()
        result = self._audit()
        self.assertEqual(result["status"],
                         "DISTRIBUTION_METRICS_COMPUTED_PROVENANCE_REVIEW_REQUIRED")
        daily = result["computed_metrics"]["dates"]
        self.assertEqual(len(daily), 2)
        self.assertEqual(daily[0]["nonnull_fraction_of_exported_universe"], 0.66666667)
        self.assertEqual(daily[0]["portfolio"]["gross_weight_hhi"], 0.38)
        self.assertEqual(daily[0]["portfolio"]["effective_gross_holdings"], 2.63157895)
        self.assertEqual(daily[0]["portfolio"]["max_sector_gross_weight_share"], 0.7)
        self.assertEqual(daily[1]["portfolio"]["max_sector_gross_weight_share"], 0.6)
        self.assertEqual(daily[1]["portfolio"]["top5_gross_weight_share"], 1.0)
        self.assertEqual(
            daily[0]["portfolio"]["gross_weight_share_on_nonnull_source_field"], 0.8)
        self.assertEqual(
            daily[0]["portfolio"]["gross_weight_share_on_missing_source_field"], 0.2)
        self.assertEqual(result["computed_metrics"]["observed_equal_value_runs"], [
            {"consecutive_exported_observations": 1, "run_count": 2},
            {"consecutive_exported_observations": 2, "run_count": 1},
        ])
        updates = result["computed_metrics"]["signal_changes_between_exported_dates"]
        self.assertEqual(updates[0]["nonnull_pairs"], 2)
        self.assertEqual(updates[0]["changed_pairs"], 1)
        self.assertEqual(updates[0]["change_fraction_of_comparable_pairs"], 0.5)
        by_sector = {r["sector"]: r for r in result["computed_metrics"]["by_sector"]}
        self.assertEqual(by_sector["Tech"]["nonnull_fraction"], 0.5)
        self.assertEqual(by_sector["Health"]["nonnull_fraction"], 1.0)
        sector_daily = result["computed_metrics"]["by_date_sector"]
        self.assertEqual(len(sector_daily), 4)
        self.assertEqual(next(row["nonnull_fraction"] for row in sector_daily
                              if row["date"] == "2026-11-20" and
                              row["sector"] == "Tech"), 0.5)
        self.assertFalse(result["computed_metrics"]["actual_BRAIN_distribution_equivalence_verified"])
        self.assertFalse(result["computed_metrics"]["concentrated_weight_RA_root_cause_established"])
        self.assertFalse(result["source_provenance_verified"])
        self.assertFalse(result["simulation_invoked"])
        self.assertFalse(result["candidate_eligible"])
        self.assertEqual(self.stored()["report"],result)
        self.assertEqual(self._audit(),result)

    def test_nonexhaustive_evidence_is_never_called_actual_universe_or_full_portfolio(self):
        self._export(claims={
            "universe_complete": False, "signal_exhaustive": False,
            "weights_exhaustive": False})
        result = self._audit()
        measured = result["computed_metrics"]
        self.assertEqual(measured["coverage_interpretation"],
                         "SAMPLE_ONLY_UNKNOWN_TRUE_UNIVERSE_COVERAGE")
        self.assertEqual(measured["portfolio_interpretation"],
                         "SAMPLE_ONLY_NO_PORTFOLIO_CONCENTRATION_INFERENCE")
        self.assertTrue(all(r["portfolio"] is None for r in measured["dates"]))
        self.assertFalse(result["simulation_authorized"])

    def test_partial_signal_export_suppresses_weight_overlap_inference(self):
        self._export(
            claims={"universe_complete": True, "signal_exhaustive": False,
                    "weights_exhaustive": True},
            signal=[
                ["2026-11-20", "A", "1"], ["2026-11-20", "C", "4"],
                ["2026-11-23", "A", "2"], ["2026-11-23", "C", "4"],
            ])
        measured = self._audit()["computed_metrics"]
        self.assertEqual(
            measured["source_field_weight_overlap_interpretation"],
            "INCOMPLETE_EXPORT_NO_WEIGHT_SIGNAL_OVERLAP_INFERENCE")
        self.assertIsNone(
            measured["dates"][0]["portfolio"][
                "gross_weight_share_on_nonnull_source_field"])
        self.assertIsNone(
            measured["dates"][0]["portfolio"][
                "gross_weight_share_on_missing_source_field"])

    def test_missing_observation_breaks_unchanged_value_runs(self):
        self._export(
            universe=[
                ["2026-11-20", "A", "Tech"],
                ["2026-11-21", "A", "Tech"],
                ["2026-11-23", "A", "Tech"],
            ],
            signal=[
                ["2026-11-20", "A", "1"],
                ["2026-11-21", "A", ""],
                ["2026-11-23", "A", "1"],
            ],
            weights=[
                ["2026-11-20", "A", "1"],
                ["2026-11-21", "A", "1"],
                ["2026-11-23", "A", "1"],
            ])
        measured = self._audit()["computed_metrics"]
        self.assertEqual(measured["observed_equal_value_runs"], [
            {"consecutive_exported_observations": 1, "run_count": 2},
        ])
        self.assertFalse(measured["daily_cadence_verified"])

    def test_hash_tampering_and_nonfinite_values_are_rejected(self):
        self._export()
        self.records["signal"].append(["2026-11-24","A","1"])
        with self.assertRaisesRegex(CanaryError, "hash differs"):
            self._audit()
        self._export(signal=[
            ["2026-11-20", "A", "NaN"], ["2026-11-20", "B", ""],
            ["2026-11-20", "C", "4"], ["2026-11-23", "A", "2"],
            ["2026-11-23", "B", ""], ["2026-11-23", "C", "4"],
        ])
        with self.assertRaisesRegex(CanaryError, "NaN or infinite"):
            self._audit()

    def test_mutating_csv_during_audit_is_rejected(self):
        self._export()

        def read_then_mutate(kind, values):
            rows = _rows(kind, values)
            if kind == "signal":
                values[0][2] = "0"
            return rows

        with patch("alpha_research.workflows.regular.canary.distribution._rows",
                   side_effect=read_then_mutate):
            with self.assertRaisesRegex(CanaryError, "changed during offline audit"):
                self._audit()
        self.assertIsNone(self.stored())

    def test_duplicate_instrument_date_and_false_exhaustive_claim_rejected(self):
        self._export(signal=[
            ["2026-11-20", "A", "1"], ["2026-11-20", "A", "2"],
            ["2026-11-20", "C", "4"], ["2026-11-23", "A", "2"],
            ["2026-11-23", "B", ""], ["2026-11-23", "C", "4"],
        ])
        with self.assertRaisesRegex(CanaryError, "duplicate instrument-date"):
            self._audit()
        self._export(signal=[
            ["2026-11-20", "A", "1"],
            ["2026-11-20", "C", "4"], ["2026-11-23", "A", "2"],
            ["2026-11-23", "B", ""], ["2026-11-23", "C", "4"],
        ])
        with self.assertRaisesRegex(CanaryError, "rows are missing"):
            self._audit()

    def test_extreme_finite_weights_cannot_overflow_portfolio_aggregation(self):
        self._export(weights=[
            ["2026-11-20", "A", "1e308"], ["2026-11-20", "B", "1e308"],
            ["2026-11-20", "C", "-0.3"], ["2026-11-23", "A", "0.2"],
            ["2026-11-23", "B", "0.2"], ["2026-11-23", "C", "-0.6"],
        ])
        with self.assertRaisesRegex(CanaryError, "overflows finite range"):
            self._audit()

    def test_wrong_alpha_or_scope_blocked(self):
        self._export()
        self.manifest["alpha_id"]="unknown"
        with self.assertRaisesRegex(CanaryError,"identity or scope"):
            self._audit()

    def test_offline_distribution_cannot_invoke_simulation_or_overwrite_original(self):
        self._export()
        first=self._audit()
        self.assertFalse(first["simulation_invoked"])
        self.assertFalse(first["alpha_submission_invoked"])
        self._export(claims=dict.fromkeys(self.manifest["completeness"],False))
        with self.assertRaisesRegex(CanaryError,"report differs"):
            self._audit()
        self.assertEqual(self.stored()["report"],first)
