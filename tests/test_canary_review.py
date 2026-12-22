"""Regression contracts for canary review."""

from alpha_research.qualification.gates import ra_correlation_check_state
from alpha_research.workflows.regular.canary import assessment as a
from alpha_research.workflows.regular.canary.service import CanaryError
from tests.canary_case import CanaryCase


class CanaryReviewTests(CanaryCase):
    def test_invalid_live_settings_are_refused_without_a_request(self):
        from alpha_research.workflows.regular.canary.service import _effective_settings

        with self.assertRaises(CanaryError):
            _effective_settings({"instrument_options": [], "simulation_settings_schema": {}})
        self.transport.request.assert_not_called()

    def test_offline_review_reports_metric_failure_and_never_promotes(self):
        out = self.observe()
        self.assertEqual(ra_correlation_check_state(out["details"]), "fail")
        self.assertFalse(out["simulation_authorized"])

    def test_offline_ra_failure_is_read_without_network(self):
        self.assertEqual(ra_correlation_check_state(self.save(self.details)), "fail")
        self.assertFalse(self.client.calls)

    def test_modified_output_rejected_not_replaced(self):
        self.immutable(status="PASS")

    def test_platform_omits_test_period_but_post_evidence_is_still_verified(self):
        echo = self.save(self.settings_input)
        del echo["testPeriod"]
        self.assertEqual(a._compare_alpha_settings(self.settings_input, echo)["not_echoed"], ["testPeriod"])

    def test_zero_length_test_period_alias_is_explicitly_recorded(self):
        for alias in ("P0Y", "P0M", "P0D"):
            self.assertEqual(
                a._compare_alpha_settings(
                    self.settings_input, self.save(dict(self.settings_input, testPeriod=alias))
                )["normalized"],
                ["testPeriod"],
            )

    def test_absent_nonoptional_setting_does_not_pass(self):
        echo = self.save(self.settings_input)
        del echo["delay"]
        with self.assertRaisesRegex(CanaryError, "delay"):
            a._compare_alpha_settings(self.settings_input, echo)

    def test_source_settings_mismatch_rejected(self):
        with self.assertRaisesRegex(CanaryError, "region"):
            a._compare_alpha_settings(
                self.settings_input, self.save(dict(self.settings_input, region="EUR"))
            )

    def test_canary_diagnosis_reads_exact_failed_ra_and_signatures(self):
        detail = self.save(self.details)
        self.assertEqual(
            [c["name"] for c in detail["is"]["checks"] if c["result"] == "FAIL"],
            ["CONCENTRATED_WEIGHT", "HIGH_TURNOVER", "LOW_SHARPE"],
        )
        self.assertEqual(ra_correlation_check_state(detail), "fail")

    def test_diagnosis_no_gateway_cli_and_original_review_immutable(self):
        self.immutable(diagnosis="accepted")
        self.assertFalse(self.client.calls)

    def test_diagnosis_blocks_invalid_ra_checks(self):
        self.details["is"]["checks"][0]["result"] = "BAD"
        self.assertEqual(ra_correlation_check_state(self.save(self.details)), "unavailable")

    def test_diagnosis_refuses_modified_audit_and_unchanged_canonical_output(self):
        self.immutable(**{"is": {"checks": []}})

    def test_missing_ra_does_not_get_assumed_pass(self):
        del self.details["is"]["checks"]
        self.assertEqual(ra_correlation_check_state(self.save(self.details)), "unavailable")
