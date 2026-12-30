"""Regression contracts for canary review."""

from alpha_research.qualification.gates import ra_correlation_check_state
from alpha_research.workflows.regular.canary import assessment as a
from alpha_research.workflows.regular.canary.service import CanaryError
from tests.canary_case import CanaryCase


class CanaryReviewTests(CanaryCase):
    def test_unverified_live_scope_and_missing_settings_are_rejected(self):
        from alpha_research.workflows.regular.canary.service import _effective_settings

        scope = {
            "InstrumentType": "EQUITY", "Region": "USA", "Delay": 1,
            "Universe": ["TOP3000"], "Neutralization": ["INDUSTRY"],
        }
        for rows, reason in (
            (None, "metadata unavailable"),
            ([], "INDUSTRY"),
            ([dict(scope, Region="EUR")], "INDUSTRY"),
            ([scope, scope], "INDUSTRY"),
            ([scope], "unsupported: decay"),
        ):
            with self.subTest(rows=rows), self.assertRaisesRegex(CanaryError, reason):
                _effective_settings({"instrument_options": rows, "simulation_settings_schema": {}})

    def test_offline_review_reports_metric_failure_and_never_promotes(self):
        out = self.observe()
        self.assertEqual(ra_correlation_check_state(out["details"]), "fail")
        self.assertFalse(out["simulation_authorized"])

    def test_modified_output_rejected_not_replaced(self):
        for update in (
            {"status": "PASS"}, {"regular": "rank(other)"}, {"is": {"checks": []}},
            {"diagnosis": "accepted"}, {"diagnosis": {"checks": ["PASS"]}},
            {"shortlist": ["unverified"]},
        ):
            with self.subTest(update=update):
                self.immutable(**update)
        self.assertFalse(self.client.calls)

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

    def test_required_settings_cannot_be_missing_or_changed(self):
        without_delay = self.settings_input.copy()
        del without_delay["delay"]
        for key, echo in (("delay", without_delay), ("region", dict(self.settings_input, region="EUR"))):
            with self.subTest(key=key), self.assertRaisesRegex(CanaryError, key):
                a._compare_alpha_settings(self.settings_input, self.save(echo))

    def test_canary_diagnosis_reads_exact_failed_ra_and_signatures(self):
        detail = self.save(self.details)
        self.assertEqual(
            [c["name"] for c in detail["is"]["checks"] if c["result"] == "FAIL"],
            ["CONCENTRATED_WEIGHT", "HIGH_TURNOVER", "LOW_SHARPE"],
        )
        self.assertEqual(ra_correlation_check_state(detail), "fail")
        self.assertFalse(self.client.calls)

    def test_invalid_or_missing_ra_checks_are_unavailable(self):
        checks = self.details["is"].pop("checks")
        checks[0]["result"] = "BAD"
        for metrics in (dict(self.details["is"], checks=checks), self.details["is"]):
            with self.subTest(metrics=metrics):
                detail = self.save({**self.details, "is": metrics})
                self.assertEqual(ra_correlation_check_state(detail), "unavailable")
