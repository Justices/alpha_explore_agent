"""Saved receipts and canonical BRAIN audit policy against PostgreSQL evidence."""

import unittest
from copy import deepcopy
from types import SimpleNamespace

from alpha_research.config import DEFAULT_CONFIG
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.qualification.gates import evaluate_candidate
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.scope_resolver import RegularScopeResolver
from alpha_research.workflows.regular.settings_validation import validate_test_period
from tests.simulation_case import SimulationCase


class TestBrainFlowRecovery(SimulationCase):
    def test_missing_target_does_not_start_model_or_simulation(self):
        self.scenario()
        with self.assertRaises(TaskStorageError):
            self.groups.read(self.grant.research_id, "missing")
        self.assertFalse(self.posts)
        self.assertEqual(self.reader.model_totals(self.task["task_id"])["calls"], 0)

    def test_resumed_runner_results_are_saved_in_agent_result_format(self):
        self.submit()
        self.complete(**{"is":{"sharpe":1.7}})
        self.reopen()
        self.assertEqual(self.again()["readback"]["members"][0]["metrics"],{"sharpe":1.7})
        self.assertEqual(self.again(),self.current())
        self.assertEqual(len(self.posts),1)

    def test_every_variant_uses_the_requested_test_period_and_pasteurization(self):
        self.scenario()
        self.settings.update(test_period="P0Y0M", pasteurization="OFF")
        self.groups.submit(self.grant, self.stage("rank(z)", "z"))
        self.assertEqual(
            [(row["settings"]["testPeriod"], row["settings"]["pasteurization"])
             for row in self.posts[0]],
            [("P0Y0M", "OFF"), ("P0Y0M", "OFF")],
        )


class TestTestPeriodSchema(unittest.TestCase):
    def setUp(self):
        self.rule = {"type": "string", "minValue": "P0Y0M0D", "maxValue": "P6Y0M0D"}

    def test_inclusive_bounds_and_supported_short_form(self):
        for value in ("P0Y0M", "P0Y0M30D", "P6Y0M0D"):
            with self.subTest(value=value):
                self.assertEqual(
                    validate_test_period(value, self.rule)["value"], value
                )

    def test_out_of_range_or_ambiguous_durations_are_blocked(self):
        for value in ("P6Y0M1D", "P5Y11M31D", "not-a-duration"):
            with self.subTest(value=value), self.assertRaises(ResearchError):
                validate_test_period(value, self.rule)

    def test_missing_or_choice_schema_is_handled_conservatively(self):
        with self.assertRaises(ResearchError):
            validate_test_period("P0Y0M", None)
        choices = {"choices": [{"value": "P0Y0M"}, {"value": "P1Y0M"}]}
        self.assertEqual(validate_test_period("P1Y0M", choices)["value"], "P1Y0M")
        with self.assertRaises(ResearchError):
            validate_test_period("P2Y0M", choices)
        for rule in (
            {"choices": [{"value": {}}]},
            {"type": "integer", "minValue": "P0Y0M0D", "maxValue": "P6Y0M0D"},
        ):
            with self.subTest(rule=rule), self.assertRaises(ResearchError):
                validate_test_period("P0Y0M", rule)


class TestCanonicalAuditPolicy(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        from alpha_research.qualification.applicability import APPROVED_RULES, RA_CHECK_NAMES

        rule = dict(reference="test-only", required=["LOW_SHARPE"],
                    excluded=sorted(RA_CHECK_NAMES - {"LOW_SHARPE"}))
        self.enterContext(patch.dict(APPROVED_RULES, {("regular", "REGULAR", "GLB", 1): rule}))
        self.details = {
            "id": "A1",
            "type": "REGULAR",
            "settings": {
                "instrumentType": "EQUITY",
                "region": "GLB",
                "universe": "TOP3000",
                "delay": 1,
                "decay": 4,
                "neutralization": "MARKET",
                "truncation": 0.08,
                "pasteurization": "ON",
                "unitHandling": "VERIFY",
                "nanHandling": "OFF",
                "language": "FASTEXPR",
                "visualization": False,
                "testPeriod": "P0Y0M",
                "maxTrade": "OFF",
            },
            "regular": {"code": "rank(field)"},
            "is": {
                "sharpe": 1.5,
                "fitness": 1.2,
                "sharpe_2y": 1.8,
                "margin": 0.001,
                "turnover": 0.2,
                "checks": [{"name": "LOW_SHARPE", "result": "PASS"}],
            },
        }
        self.config = deepcopy(DEFAULT_CONFIG)
        self.config["gate"].update(
            {
                "sharpe_min": 1.4,
                "prod_corr_max": 0.8,
                "self_corr_max": 0.8,
                "pairwise_corr_max": 0.5,
            }
        )
        self.correlations = {"prod": 0.4, "self": 0.5, "pairwise": {}}
        self.agent=SimpleNamespace(scope_resolver=RegularScopeResolver(gateway=None,config=self.config,decisions=None))

    def test_custom_gate_configuration_is_validated_without_forcing_defaults(self):
        self.agent.scope_resolver.validate_policy()
        self.config["gate"].pop("risk_neutralized_sharpe_min")
        self.config["gate"].pop("risk_neutralized_fitness_min")
        self.agent.scope_resolver.validate_policy()
        for value in (float("nan"), float("inf"), True, "0.7"):
            with self.subTest(value=value):
                self.config["gate"]["prod_corr_max"] = value
                with self.assertRaises(ResearchError):
                    self.agent.scope_resolver.validate_policy()
        self.config["gate"]["prod_corr_max"] = 1.01
        with self.assertRaises(ResearchError):
            self.agent.scope_resolver.validate_policy()
        self.config["gate"]["prod_corr_max"] = 0.7
        self.config["gate"]["turnover_min"] = 0.4
        self.config["gate"]["turnover_max"] = 0.3
        with self.assertRaises(ResearchError):
            self.agent.scope_resolver.validate_policy()

    def test_stricter_project_metric_threshold_is_never_overridden(self):
        self.config["gate"]["sharpe_min"] = 1.6
        result = evaluate_candidate(self.details, {"checks": self.details["is"]["checks"]},
                                    "GLB", self.config, correlations=self.correlations)
        self.assertIn("sharpe", result["failures"])

    def test_risk_neutralized_metrics_use_project_thresholds(self):
        self.config["gate"].update(
            {"risk_neutralized_sharpe_min": 0.8, "risk_neutralized_fitness_min": 0.6}
        )
        risk = {"sharpe": 0.9, "fitness": 0.65, "margin": 0.001}
        self.details["is"]["riskNeutralized"] = deepcopy(risk)
        result = evaluate_candidate(self.details, {"checks": self.details["is"]["checks"]},
                                    "GLB", self.config, correlations=self.correlations)
        self.assertEqual(result["status"], "CANDIDATE")

    def test_legacy_config_uses_existing_risk_defaults(self):
        self.config["gate"].pop("risk_neutralized_sharpe_min")
        self.config["gate"].pop("risk_neutralized_fitness_min")
        self.details["is"]["riskNeutralized"] = {
            "sharpe": 0.9,
            "fitness": 0.65,
            "margin": 0.001,
        }
        verdict = evaluate_candidate(
            self.details,
            {"checks": self.details["is"]["checks"]},
            "GLB",
            self.config,
            correlations=self.correlations,
            operator_count=1,
        )
        self.assertIn("risk_neutralized_sharpe", verdict["failures"])
        self.assertIn("risk_neutralized_fitness", verdict["failures"])

    def test_unreadable_risk_threshold_remains_pending(self):
        self.config["gate"]["risk_neutralized_sharpe_min"] = None
        self.details["is"]["riskNeutralized"] = {
            "sharpe": 1.2,
            "fitness": 0.9,
            "margin": 0.001,
        }
        verdict = evaluate_candidate(
            self.details,
            {"checks": self.details["is"]["checks"]},
            "GLB",
            self.config,
            correlations=self.correlations,
            operator_count=1,
        )
        self.assertIn(
            "risk_neutralized_sharpe_threshold_unavailable", verdict["pending"]
        )

if __name__ == "__main__":
    unittest.main()
