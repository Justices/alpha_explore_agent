"""Qualification decisions on observed platform data."""

import unittest

from alpha_research.qualification import gates as gatekeeper
from alpha_research.config import DEFAULT_CONFIG


class TestConfig(unittest.TestCase):
    def test_no_implicit_research_scope_or_effective_settings(self):
        scope = DEFAULT_CONFIG["scope"]
        for key in (
            "region",
            "universe",
            "delay",
            "decay",
            "neutralization",
            "truncation",
            "pasteurization",
            "unit_handling",
            "nan_handling",
            "test_period",
            "max_trade",
        ):
            self.assertIsNone(scope[key], key)


class TestGatekeeper(unittest.TestCase):
    def test_individual_and_pairwise_limits_use_strict_absolute_values(self):
        for prod, own, pairs, allowed in (
            (0.6999, 0.5, {}, True),
            (0.70, 0.5, {}, False),
            (0.7001, 0.5, {}, False),
            (-0.8, 0.1, {}, False),
            (0.1, -0.8, {}, False),
            (0.1, 0.1, {"A1": 0.399}, True),
            (0.1, 0.1, {"A1": 0.40}, False),
            (0.1, 0.1, {"A1": -0.40}, False),
        ):
            with self.subTest(prod=prod, own=own, pairs=pairs):
                detail = {"is": {"sharpe": 1.8, "fitness": 1.2, "sharpe_2y": 1.7,
                                 "margin": 0.001, "turnover": 0.2}}
                checks = {"checks": [{"name": "LOW_2Y_SHARPE", "result": "PASS", "value": 1.7}]}
                audit = gatekeeper.evaluate_candidate(
                    detail, checks, "GLB", DEFAULT_CONFIG, correlations={"prod": prod, "self": own},
                    pairwise=pairs, expected_pairwise_ids=list(pairs),
                )
                self.assertEqual(audit["status"] == "CANDIDATE", allowed)
                if not allowed:
                    self.assertTrue(audit["failures"] or audit["status"] == "PAIRWISE_CONFLICT")

    def test_failed_ra_blocks_correlation(self):
        detail = {"is": {"sharpe": 1.8, "fitness": 1.2, "sharpe_2y": 1.7, "margin": 0.001, "turnover": 0.2}}
        checks = {"checks": [{"name": "LOW_2Y_SHARPE", "result": "FAIL", "value": 1.7}]}
        audit = gatekeeper.evaluate_candidate(detail, checks, "GLB", DEFAULT_CONFIG)
        self.assertEqual(audit["status"], "RA_FAILED")
        self.assertFalse(audit["correlation_allowed"])

    def test_pending_ra_blocks_correlation_and_candidate(self):
        detail = {"is": {"sharpe": 1.8, "fitness": 1.2, "sharpe_2y": 1.7, "margin": 0.001, "turnover": 0.2}}
        checks = {"checks": [{"name": "LOW_2Y_SHARPE", "result": "PENDING", "value": 1.7}]}
        audit = gatekeeper.evaluate_candidate(
            detail,
            checks,
            "GLB",
            DEFAULT_CONFIG,
            correlations={"prod": 0.7, "self": 0.7},
            expected_pairwise_ids=[],
        )
        self.assertFalse(audit["correlation_allowed"])
        self.assertIn(audit["status"], {"CHECKS_PENDING", "EVIDENCE_PENDING"})

    def test_zero_ra_failures_allow_correlation_even_when_sharpe_fails(self):
        detail = {"is": {"sharpe": 1.2}}
        checks = {"checks": [{"name": "LOW_SHARPE", "result": "PASS"}]}
        audit = gatekeeper.evaluate_candidate(detail, checks, "GLB", DEFAULT_CONFIG)
        self.assertTrue(audit["correlation_allowed"])
        self.assertIn("sharpe", audit["failures"])

    def test_regular_candidates_have_no_ppa_operator_limit(self):
        detail = {"is": {"sharpe": 1.8, "fitness": 1.2, "sharpe_2y": 1.7, "margin": 0.001, "turnover": 0.2}}
        checks = {"checks": [{"name": "LOW_SHARPE", "result": "PASS"}]}
        evidence = {"correlations": {"prod": 0.2, "self": 0.3}}
        for count in (None, 8, 9, 20):
            with self.subTest(count=count):
                verdict = gatekeeper.evaluate_candidate(
                    detail, checks, "USA", DEFAULT_CONFIG, operator_count=count, **evidence
                )
                self.assertEqual(verdict["status"], "CANDIDATE")

    def test_malformed_check_row_cannot_establish_readable_ra(self):
        detail = {"is": {"sharpe": 1.8}}
        checks = {"checks": [{"name": "LOW_SHARPE", "result": "PASS"}, {"result": "PASS"}]}
        audit = gatekeeper.evaluate_candidate(detail, checks, "GLB", DEFAULT_CONFIG)
        self.assertFalse(audit["correlation_allowed"])
        self.assertIn("ra_checks_unavailable", audit["pending"])

    def test_complete_gate_accepts_below_individual_limit_and_rejects_pairwise_limit(self):
        detail = {"is": {"sharpe": 1.8, "fitness": 1.2, "sharpe_2y": 1.7, "margin": 0.001, "turnover": 0.2}}
        checks = {"checks": [{"name": "LOW_2Y_SHARPE", "result": "PASS", "value": 1.7}]}
        kwargs = {"correlations": {"prod": 0.699, "self": 0.699}, "expected_pairwise_ids": ["OLD"]}
        audit = gatekeeper.evaluate_candidate(
            detail, checks, "GLB", DEFAULT_CONFIG, pairwise={"OLD": 0.39}, **kwargs
        )
        self.assertEqual(audit["status"], "CANDIDATE")
        audit = gatekeeper.evaluate_candidate(
            detail, checks, "GLB", DEFAULT_CONFIG, pairwise={"OLD": 0.4}, **kwargs
        )
        self.assertEqual(audit["status"], "PAIRWISE_CONFLICT")

    def test_correlation_parser_rejects_empty_self_recordset(self):
        raw = {
            "checks": {
                "production": {"max_correlation": 0.5, "correlation_data": {"max": 0.5}},
                "self": {"max_correlation": 0.0, "correlation_data": {"records": [], "count": 0}},
            }
        }
        parsed = gatekeeper.parse_correlations(raw, expected_pairwise_ids=[])
        self.assertEqual(parsed["prod"], 0.5)
        self.assertIsNone(parsed["self"])

    def test_correlation_parser_reads_named_pair_from_complete_recordset(self):
        raw = {
            "checks": {
                "production": {"max_correlation": 0.5, "correlation_data": {"max": 0.5}},
                "self": {
                    "max_correlation": 0.39,
                    "correlation_data": {
                        "count": 1,
                        "next": None,
                        "schema": {"properties": [{"name": "alphaId"}, {"name": "correlation"}]},
                        "records": [["OLD", 0.39]],
                    },
                },
            }
        }
        parsed = gatekeeper.parse_correlations(raw, expected_pairwise_ids=["OLD"])
        self.assertEqual(parsed["self"], 0.39)
        self.assertEqual(parsed["pairwise"], {"OLD": 0.39})
