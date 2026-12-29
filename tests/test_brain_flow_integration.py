"""Saved receipts and canonical BRAIN audit policy against PostgreSQL evidence."""
import unittest
from copy import deepcopy
from types import SimpleNamespace

from alpha_research.config import DEFAULT_CONFIG
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.qualification.audit_policy import reconcile_audit_rows
from alpha_research.qualification.gates import evaluate_candidate
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.scope_resolver import RegularScopeResolver
from alpha_research.workflows.regular.settings_validation import validate_test_period
from tests.postgresql_instance import checkpoint_evidence
from tests.simulation_case import SimulationCase


class TestBrainFlowRecovery(SimulationCase):
    def test_legacy_probe_draft_without_runner_ids_stops_before_model_call(self):
        self.scenario()
        with self.assertRaises(TaskStorageError):self.groups.read(self.grant.research_id,"missing")
        self.assertFalse(self.posts)
        self.assertEqual(self.reader.model_totals(self.task["task_id"])["calls"],0)

    def test_resumed_runner_results_are_saved_in_agent_result_format(self):
        self.submit()
        self.complete(**{"is":{"sharpe":1.7}})
        self.reopen()
        self.assertEqual(self.again()["readback"]["members"][0]["metrics"],{"sharpe":1.7})
        self.assertEqual(self.again(),self.current())
        self.assertEqual(len(self.posts),1)

class TestIndependentSettings(SimulationCase):
    def setUp(self):
        super().setUp()
        self.scenario()

    def _run(self):
        self.groups.submit(self.grant,self.stage("rank(z)","z"))
        return self.posts[0]

    def test_test_period_is_forwarded_in_every_runner_variant(self):
        self.settings["test_period"] = "P0Y0M"
        rows = self._run()
        self.assertEqual(
            [row["settings"]["testPeriod"] for row in rows], ["P0Y0M", "P0Y0M"]
        )

    def test_pasteurization_override_is_forwarded_to_runner(self):
        self.settings["pasteurization"] = "OFF"
        rows = self._run()
        self.assertEqual(
            [row["settings"]["pasteurization"] for row in rows], ["OFF", "OFF"]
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
        self.settings = {
            "instrument_type": "EQUITY",
            "region": "GLB",
            "universe": "TOP3000",
            "delay": 1,
            "decay": 4,
            "neutralization": "MARKET",
            "truncation": 0.08,
            "pasteurization": "ON",
            "unit_handling": "VERIFY",
            "nan_handling": "OFF",
            "language": "FASTEXPR",
            "visualization": False,
            "test_period": "P0Y0M",
            "max_trade": "OFF",
        }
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
        self.prereg = {
            "dataset_id": "analyst69",
            "scope": {"region": "GLB", "universe": "TOP3000", "delay": 1},
            "simulation_settings": deepcopy(self.settings),
            "variants": [{"expression": "rank(field)"}],
            "operator_counts": {"rank(field)": 1},
        }
        self.readback = {
            "A1": {
                "details": deepcopy(self.details),
                "review": {
                    "verdict": "CLEAR",
                    "reason": "reviewed",
                    "evidence_refs": ["readback"],
                },
            }
        }
        self.audit = {
            "alpha_id": "A1",
            "candidate_eligible": True,
            "local_self_correlation": dict(limit=.8, value=.3, comparison_count=2, window_years=4,
                                            status="pass", complete=True),
            "candidate_status": "candidate",
            "candidate_metric_failures": [],
            "gate_failures": [],
            "gate_pending": [],
            "raw_details": deepcopy(self.details),
            "prod_corr": 0.4,
            "self_corr": 0.5,
            "expression": "rank(field)",
            "field_admission": {
                "passed": True,
                "dataset": "analyst69",
                "scope": {
                    "region": "GLB",
                    "universe": "TOP3000",
                    "delay": 1,
                    "instrument_type": "EQUITY",
                },
                "fields": [{"id": "field"}],
                "failures": [],
            },
            "pairwise_state": "not_applicable",
            "pairwise": [],
        }
        self.audit_rows = [self.audit]
        self.agent=SimpleNamespace(scope_resolver=RegularScopeResolver(gateway=None,config=self.config,decisions=None))

    def _run(self):
        verdict = evaluate_candidate(
            self.details,
            {"checks": self.details["is"]["checks"]},
            "GLB",
            self.config,
            correlations=self.correlations,
            pairwise=self.correlations["pairwise"],
            expected_pairwise_ids=list(self.correlations["pairwise"]),
            operator_count=1,
        )
        verdict["correlations"] = deepcopy(self.correlations)
        saved=checkpoint_evidence(rows=self.audit_rows,readback=self.readback,prereg=self.prereg)
        return reconcile_audit_rows("A1",saved["rows"],verdict,saved["readback"]["A1"],saved["prereg"],self.config,"rank(field)")

    def test_incomplete_applicability_cannot_be_replaced_by_an_external_pass(self):
        from unittest.mock import patch
        from alpha_research.qualification.applicability import APPROVED_RULES

        with patch.dict(APPROVED_RULES, {}, clear=True):
            audit = self._run()
            self.assertIn("ra_applicability_unverified", audit["pending"])
            self.assertNotEqual(audit["status"], "CANDIDATE")

    def test_external_metric_threshold_does_not_override_project_threshold(self):
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "failed",
                "candidate_metric_failures": ["primary_sharpe"],
                "gate_failures": ["primary_sharpe"],
            }
        )
        verdict = self._run()
        self.assertEqual(verdict["status"], "CANDIDATE")
        self.assertEqual(
            verdict["canonical_audit"]["gate_failures"], ["primary_sharpe"]
        )
        self.assertEqual(verdict["canonical_audit"]["gate_config"]["sharpe_min"], 1.4)

    def test_regular_audit_does_not_enforce_ppa_operator_or_field_limits(self):
        self.prereg["operator_counts"]["rank(field)"] = 9
        self.audit["field_admission"]["fields"] = [
            {"id": name} for name in ("field", "field_b", "field_c", "field_d")
        ]
        self.assertEqual(self._run()["status"], "CANDIDATE")

    def test_ppa_audit_rechecks_structural_evidence(self):
        self.prereg["research_type"] = "PPA"
        self.prereg["operator_counts"]["rank(field)"] = 9
        self.prereg["validation"] = {
            "rank(field)": {"fields": ["field"], "operator_count": 9}
        }
        verdict = self._run()
        self.assertNotEqual(verdict["status"], "CANDIDATE")
        self.assertIn("ppa_operator_count", verdict["failures"])

    def test_ppa_audit_requires_fields_to_match_pre_backtest_evidence(self):
        self.prereg["research_type"] = "PPA"
        self.prereg["validation"] = {
            "rank(field)": {"fields": ["field", "other"], "operator_count": 1}
        }
        verdict = self._run()
        self.assertEqual(verdict["status"], "PENDING_FULL_AUDIT")
        self.assertIn("ppa_field_count_unavailable", verdict["pending"])

    def test_ppa_audit_enforces_one_sharpe_even_with_a_lower_candidate_setting(self):
        self.config["gate"]["sharpe_min"] = 0.5
        for details in (
            self.details,
            self.readback["A1"]["details"],
            self.audit["raw_details"],
        ):
            details["is"]["sharpe"] = 0.99
        self.prereg["research_type"] = "PPA"
        self.prereg["validation"] = {
            "rank(field)": {"fields": ["field"], "operator_count": 1}
        }
        verdict = self._run()
        self.assertNotEqual(verdict["status"], "CANDIDATE")
        self.assertIn("ppa_sharpe", verdict["failures"])

    def test_complete_local_evidence_does_not_override_project_metric_failure(self):
        self.audit.pop("candidate_eligible")
        self.audit.update(
            {
                "audit_kind": "local_evidence",
                "evidence_complete": True,
                "candidate_status": "evidence_complete",
            }
        )
        self.config["gate"]["sharpe_min"] = 1.6
        verdict = self._run()
        self.assertNotEqual(verdict["status"], "CANDIDATE")
        self.assertTrue(verdict["canonical_audit"]["evidence_complete"])
        self.assertIn("sharpe", verdict["failures"])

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
        self.assertNotEqual(self._run()["status"], "CANDIDATE")

    def test_risk_neutralized_metrics_use_project_thresholds(self):
        self.config["gate"].update(
            {"risk_neutralized_sharpe_min": 0.8, "risk_neutralized_fitness_min": 0.6}
        )
        risk = {"sharpe": 0.9, "fitness": 0.65, "margin": 0.001}
        self.details["is"]["riskNeutralized"] = deepcopy(risk)
        self.readback["A1"]["details"]["is"]["riskNeutralized"] = deepcopy(risk)
        self.audit["raw_details"]["is"]["riskNeutralized"] = deepcopy(risk)
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "failed",
                "candidate_metric_failures": [
                    "risk_neutralized_sharpe",
                    "risk_neutralized_fitness",
                ],
                "gate_failures": [
                    "risk_neutralized_sharpe",
                    "risk_neutralized_fitness",
                ],
            }
        )
        self.assertEqual(self._run()["status"], "CANDIDATE")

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

    def test_unverified_research_evidence_remains_pending(self):
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "checks_pending",
                "gate_pending": ["pre_backtest_evidence_unverified"],
            }
        )
        verdict = self._run()
        self.assertEqual(verdict["status"], "PENDING_FULL_AUDIT")
        self.assertIn(
            "canonical_audit:pre_backtest_evidence_unverified", verdict["pending"]
        )

    def test_unknown_audit_failure_is_pending(self):
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "failed",
                "gate_failures": ["future_unknown_gate"],
            }
        )
        verdict = self._run()
        self.assertEqual(verdict["status"], "PENDING_FULL_AUDIT")
        self.assertTrue(
            any("future_unknown_gate" in item for item in verdict["pending"])
        )

    def test_external_pair_conflict_uses_project_limit(self):
        self.correlations["pairwise"] = {"B1": 0.45}
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "pairwise_conflict",
                "gate_pending": ["pairwise_conflict_requires_user_choice"],
                "pairwise_state": "evaluated",
                "pairwise": [
                    {"pair": ["A1", "B1"], "corr": 0.45, "verdict": "conflict"}
                ],
            }
        )
        self.assertEqual(self._run()["status"], "CANDIDATE")

    def test_additional_audit_pair_obeys_project_limit(self):
        self.config["gate"]["pairwise_corr_max"] = 0.4
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "pairwise_conflict",
                "gate_pending": ["pairwise_conflict_requires_user_choice"],
                "pairwise_state": "evaluated",
                "pairwise": [
                    {"pair": ["A1", "B1"], "corr": 0.45, "verdict": "conflict"}
                ],
            }
        )
        verdict = self._run()
        self.assertEqual(verdict["status"], "PAIRWISE_CONFLICT")
        self.assertIn("pairwise:B1", verdict["failures"])

    def test_external_correlation_failure_uses_project_limit(self):
        self.correlations["self"] = 0.75
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "failed",
                "self_corr": 0.75,
                "gate_failures": ["individual_correlation_exceeded"],
            }
        )
        self.assertEqual(self._run()["status"], "CANDIDATE")

    def test_self_correlation_at_project_limit_is_rejected(self):
        self.correlations["self"] = 0.8
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "failed",
                "self_corr": 0.8,
                "gate_failures": ["individual_correlation_exceeded"],
            }
        )
        self.assertEqual(self._run()["status"], "CORR_REJECTED")

    def test_pairwise_correlation_at_project_limit_conflicts(self):
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "pairwise_conflict",
                "gate_pending": ["pairwise_conflict_requires_user_choice"],
                "pairwise_state": "evaluated",
                "pairwise": [
                    {"pair": ["A1", "B1"], "corr": 0.5, "verdict": "conflict"}
                ],
            }
        )
        verdict = self._run()
        self.assertEqual(verdict["status"], "PAIRWISE_CONFLICT")
        self.assertIn("pairwise:B1", verdict["failures"])

    def test_audit_correlation_uses_stricter_project_limit(self):
        self.config["gate"]["prod_corr_max"] = 0.6
        self.audit["prod_corr"] = 0.65
        verdict = self._run()
        self.assertEqual(verdict["status"], "CORR_REJECTED")
        self.assertIn("prod_correlation", verdict["failures"])

    def test_unavailable_audit_correlation_requires_complete_local_evidence(self):
        self.correlations["self"] = 0.75
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "checks_pending",
                "prod_corr": None,
                "self_corr": None,
                "gate_pending": ["individual_correlation_unavailable"],
            }
        )
        self.assertEqual(self._run()["status"], "PENDING_FULL_AUDIT")
        self.readback["A1"]["correlation_raw"] = {
            "checks": {
                "production": {"correlation_data": {"max": 0.4}},
                "self": {
                    "correlation_data": {
                        "count": 1,
                        "next": None,
                        "schema": {
                            "properties": [{"name": "alphaId"}, {"name": "correlation"}]
                        },
                        "records": [["OTHER", 0.75]],
                    }
                },
            }
        }
        self.assertEqual(self._run()["status"], "CANDIDATE")

    def test_invalid_audit_pair_is_unresolved(self):
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "checks_pending",
                "gate_pending": ["pairwise_correlation_unavailable"],
                "pairwise_state": "evaluated",
                "pairwise": [
                    {"pair": ["A1", "B1"], "corr": None, "verdict": "pending"}
                ],
            }
        )
        verdict = self._run()
        self.assertEqual(verdict["status"], "PENDING_FULL_AUDIT")
        self.assertIn(
            "canonical_audit:pairwise_evidence_unavailable", verdict["pending"]
        )

    def test_later_platform_failure_is_not_ignored(self):
        self.audit["raw_details"]["is"]["checks"][0]["result"] = "FAIL"
        self.audit.update(
            {
                "candidate_eligible": False,
                "candidate_status": "failed",
                "candidate_metric_failures": ["ra_failed_count"],
                "gate_failures": ["ra_failed_count"],
            }
        )
        verdict = self._run()
        self.assertNotEqual(verdict["status"], "CANDIDATE")
        self.assertIn("ra:LOW_SHARPE", verdict["failures"])

    def test_other_platform_check_failure_is_not_ignored(self):
        check = {"name": "NEW_PLATFORM_CHECK", "result": "FAIL"}
        for details in (
            self.details,
            self.readback["A1"]["details"],
            self.audit["raw_details"],
        ):
            details["is"]["checks"].append(deepcopy(check))
        verdict = self._run()
        self.assertNotEqual(verdict["status"], "CANDIDATE")
        self.assertIn("platform_check:NEW_PLATFORM_CHECK", verdict["failures"])

    def test_other_pending_platform_check_is_unresolved(self):
        check = {"name": "NEW_PLATFORM_CHECK", "result": "PENDING"}
        for details in (
            self.details,
            self.readback["A1"]["details"],
            self.audit["raw_details"],
        ):
            details["is"]["checks"].append(deepcopy(check))
        verdict = self._run()
        self.assertEqual(verdict["status"], "PENDING_FULL_AUDIT")
        self.assertIn("platform_check_pending:NEW_PLATFORM_CHECK", verdict["pending"])

    def test_duplicate_or_incomplete_audit_rows_are_pending(self):
        self.audit_rows = [self.audit, deepcopy(self.audit)]
        self.assertEqual(self._run()["status"], "PENDING_FULL_AUDIT")
        self.audit_rows = [{"alpha_id": "A1", "candidate_eligible": True}]
        self.assertEqual(self._run()["status"], "PENDING_FULL_AUDIT")

    def test_mismatched_admission_or_settings_are_pending(self):
        self.audit["field_admission"]["dataset"] = "other"
        self.assertEqual(self._run()["status"], "PENDING_FULL_AUDIT")
        self.audit["field_admission"]["dataset"] = "analyst69"
        self.audit["raw_details"]["settings"]["testPeriod"] = "P1Y0M"
        self.assertEqual(self._run()["status"], "PENDING_FULL_AUDIT")

    def test_changed_readback_remains_pending_even_if_metrics_pass(self):
        self.audit["raw_details"]["is"]["sharpe"] = 1.7
        verdict = self._run()
        self.assertEqual(verdict["status"], "PENDING_FULL_AUDIT")
        self.assertIn("canonical_audit:readback_changed", verdict["pending"])


if __name__ == "__main__":
    unittest.main()
