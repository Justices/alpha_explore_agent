"""Offline release decisions given externally supplied audit observations."""
import copy
import unittest

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.release.gate import inspect_production_release_gate
from alpha_research.orchestration.release.matrix import inspect_research_release
from alpha_research.state.fingerprint import fingerprint_json
from tests.grant_case import GrantCase

_SCOPE = {"region": "USA", "delay": 1, "universe": "TOP3000", "instrument_type": "EQUITY"}


class IntegratedOfflineTests(GrantCase):
    def setUp(self):
        super().setUp()
        base = dict(schema_version=1, task_id=self.task_id, permission_to_dispatch=False,
                    automatic_retry_allowed=False)
        self.billing = dict(
            base, status="RELEASE_INVOICE_MATCHED_UNTRUSTED_INPUT", provider_hostname="api.deepseek.com",
            invoice_id="invoice-example-1", currency="USD", operation_count=1, reserved_total_usd_micros=1000,
            estimated_total_usd_micros=200, billed_total_usd_micros=200, variance_total_usd_micros=0,
            findings=[dict(attempt_id="a1", provider_operation_id="op1", reserved_usd_micros=1000,
                           estimated_usd_micros=200, billed_usd_micros=200, variance_usd_micros=0,
                           reservation_breached=False)],
            invoice_rows_sha256="1"*64, reservation_rows_sha256="2"*64, provider_invoice_independently_verified=False,
            independent_invoice_source_authenticated=False, settlement_authorized=False,
            budget_refund_authorized=False, real_provider_invoked=False,
        )
        self.brain = dict(
            base, status="RELEASE_BRAIN_READ_FRAME_AUDITED_NO_LIVE", session_evidence_sha256="3"*64,
            grant_ack_sha256="4"*64, research_receipt_sha256="5"*64, scope=_SCOPE, source_alpha_id=None,
            frame_digests=["6"*64], frame_batch_sha256="7"*64, frame_count=1, read_only_frames_valid=True,
            authority_stop_state="ARMED", local_offline_admission_passed=True,
            platform_session_independently_authenticated=False, independent_brain_read_permission_verified=False,
            driver_started=False, brain_read_invoked=False, brain_simulation_invoked=False, alpha_submission_invoked=False,
        )
        self.canary = dict(
            base, status="RELEASE_CANARY_OFFLINE_OBSERVATION_ONLY", monitor_sha256="8"*64,
            monitor_age_seconds=0, monitor_age_microseconds=0, heartbeat_limit_seconds=90,
            stop_state="ARMED", stop_latched=False, stop_required=False, reasons=[],
            billing_report_sha256=fingerprint_json(self.billing), brain_report_sha256=fingerprint_json(self.brain),
            operator_admin_stop_required=False, admin_stop_invoked=False, watchdog_executed=False,
            independent_canary_attested=False, live_canary_authorized=False, model_call_authorized=False,
            brain_read_authorized=False, brain_simulation_authorized=False, alpha_submission_authorized=False,
        )

    def test_release_links_all_three_evidence_digests(self):
        brain = self.brain
        canary = self.canary
        release = inspect_research_release(
            self.runner, self.task_id, billing_report=self.billing,
            brain_report=brain, canary_report=canary,)
        self.assertEqual(release["status"], "RELEASE_PRODUCTION_BLOCKED")
        self.assertEqual(release["milestones"]["platform_read"],
                         "RELEASE_BRAIN_READ_FRAME_AUDITED_NO_LIVE",)
        self.assertFalse(release["production_authorized"])
        self.assertIn("RELEASE_REAL_PROVIDER_INVOICE_SOURCE_NOT_ATTESTED",
                      release["blockers"])
        forged = {**canary, "brain_report_sha256": "f" * 64}
        with self.assertRaises(ResearchControlError):
            inspect_research_release(
                self.runner, self.task_id, billing_report=self.billing,
                brain_report=brain, canary_report=forged,)
        altered = copy.deepcopy(self.billing)
        altered["findings"][0]["billed_usd_micros"] += 1
        with self.assertRaises(ResearchControlError):
            inspect_research_release(
                self.runner, self.task_id, billing_report=altered)

    def test_reconciliation_survives_combined_release(self):
        mismatch = dict(self.billing, status="RELEASE_RECONCILIATION_REQUIRED", billed_total_usd_micros=210,
                        variance_total_usd_micros=10,
                        findings=[dict(self.billing["findings"][0], billed_usd_micros=210, variance_usd_micros=10)])
        brain = self.brain
        canary = dict(self.canary, status="RELEASE_CANARY_STOP_REQUIRED", stop_required=True,
                      operator_admin_stop_required=True, reasons=["RELEASE_BILLING_RECONCILIATION_REQUIRED"],
                      billing_report_sha256=fingerprint_json(mismatch))
        result = inspect_research_release(
            self.runner, self.task_id, billing_report=mismatch,
            brain_report=brain, canary_report=canary,)
        self.assertIn("RELEASE_BILLING_RECONCILIATION_REQUIRED",
                      result["blockers"])
        self.assertEqual(result["milestones"]["billing"],
                         "RELEASE_RECONCILIATION_REQUIRED")
        self.assertFalse(result["production_authorized"])

    def test_forged_positive_permission_is_rejected(self):
        report = self.brain
        forged = {**report, "brain_read_invoked": True}
        with self.assertRaises(ResearchControlError):
            inspect_research_release(
                self.runner, self.task_id, brain_report=forged)
        healthy = self.canary
        forged = {**healthy, "admin_stop_invoked": True}
        with self.assertRaises(ResearchControlError):
            inspect_research_release(
                self.runner, self.task_id, canary_report=forged)

    def test_brain_release_rejects_contradictory_state_and_scope(self):
        good = self.brain
        for mutation in (
            {"status": "RELEASE_BRAIN_READ_SCOPE_DENIED"},
            {"status": "RELEASE_BRAIN_READ_STOP_LATCHED"},
            {"authority_stop_state": "STOPPED"},
            {"local_offline_admission_passed": False},
            {"read_only_frames_valid": False},
            {"scope": {**_SCOPE, "region": "CHN"}},
            {"source_alpha_id": "other-alpha"},
        ):
            with self.subTest(mutation=mutation):
                bad = {**good, **mutation}
                with self.assertRaises(ResearchControlError):
                    inspect_research_release(
                        self.runner, self.task_id, brain_report=bad)

    def test_billing_release_rejects_repeated_attempt_or_operation(self):
        row = self.billing["findings"][0]
        for duplicate in (dict(row, attempt_id="a2"), dict(row, provider_operation_id="op2")):
            forged = dict(self.billing, findings=[row, duplicate], operation_count=2, reserved_total_usd_micros=2000,
                          estimated_total_usd_micros=400, billed_total_usd_micros=400)
            with self.subTest(duplicate=duplicate), self.assertRaisesRegex(ResearchControlError, "duplicate"):
                inspect_research_release(self.runner, self.task_id, billing_report=forged)

    def test_billing_release_rejects_forged_invoice_metadata(self):
        for mutation in (
            {"provider_hostname": "api.evil.example"},
            {"currency": "CNY"},
            {"invoice_id": ""},
            {"invoice_rows_sha256": "wrong"},
            {"reservation_rows_sha256": None},
            {"independent_invoice_source_authenticated": True},
        ):
            with self.subTest(mutation=mutation):
                forged = {**self.billing, **mutation}
                with self.assertRaises(ResearchControlError):
                    inspect_research_release(
                        self.runner, self.task_id, billing_report=forged)

    def test_canary_release_rejects_suppressed_incidents(self):
        brain = self.brain
        clean = self.canary
        stopped = dict(clean, status="RELEASE_CANARY_STOP_ALREADY_LATCHED", stop_state="STOPPED",
                       stop_latched=True, stop_required=True, reasons=["RELEASE_GLOBAL_STOP_LATCHED"])
        for forged in (
            {**stopped, "reasons": []},
            {**clean, "monitor_age_seconds": None},
            {**clean, "reasons": ["RELEASE_MONITOR_MISSING"],
             "status": "RELEASE_CANARY_STOP_REQUIRED", "stop_required": True,
             "operator_admin_stop_required": True,},
        ):
            with self.subTest(forged=forged):
                with self.assertRaises(ResearchControlError):
                    inspect_research_release(
                        self.runner, self.task_id, canary_report=forged)
        mismatched = copy.deepcopy(self.billing)
        mismatched["findings"][0]["billed_usd_micros"] += 10
        mismatched["findings"][0]["variance_usd_micros"] += 10
        mismatched["variance_total_usd_micros"] += 10
        mismatched["billed_total_usd_micros"] += 10
        mismatched["status"] = "RELEASE_RECONCILIATION_REQUIRED"
        forged = {**clean,
                  "billing_report_sha256": fingerprint_json(mismatched)}
        with self.assertRaises(ResearchControlError):
            inspect_research_release(
                self.runner, self.task_id, billing_report=mismatched,
                brain_report=brain, canary_report=forged,)

    def test_rejects_non_string_enum_and_unhashable_inputs(self):
        cases = (
            ("billing", {"status": []}),
            ("billing", {"provider_hostname": []}),
            ("brain", {"status": []}),
            ("brain", {"authority_stop_state": []}),
            ("canary", {"status": []}),
            ("canary", {"stop_state": []}),
        )
        reports = {
            "billing": self.billing, "brain": self.brain,
            "canary": self.canary,
        }
        for kind, mutation in cases:
            with self.subTest(kind=kind, mutation=mutation):
                data = {**reports[kind], **mutation}
                kwargs = {kind + "_report": data}
                with self.assertRaises(ResearchControlError):
                    inspect_research_release(self.runner, self.task_id, **kwargs)

    def test_integrated_release_rejects_extra_positive_authority_fields(self):
        reports = {
            "billing_report": self.billing,
            "brain_report": self.brain,
            "canary_report": self.canary,
        }
        for component, source in reports.items():
            with self.subTest(component=component):
                forged = {**source, "production_authorized": True}
                with self.assertRaises(ResearchControlError):
                    inspect_research_release(
                        self.runner, self.task_id, **{component: forged})

    def test_release_without_reports_denies_dispatch(self):
        report = inspect_research_release(self.runner, self.task_id)
        self.assertFalse(report["permission_to_dispatch"])

    def test_canary_heartbeat_policy_is_auditable(self):
        report = dict(self.canary, monitor_age_microseconds=91_000_000, monitor_age_seconds=91,
                      reasons=["RELEASE_MONITOR_STALE"], status="RELEASE_CANARY_STOP_REQUIRED",
                      stop_required=True, operator_admin_stop_required=True)
        result = inspect_research_release(self.runner, self.task_id, canary_report=report)
        self.assertEqual(result["milestones"]["canary_supervision"], "RELEASE_CANARY_STOP_REQUIRED")
        for mutation in (
            {"reasons": [], "status": "RELEASE_CANARY_OFFLINE_OBSERVATION_ONLY",
             "stop_required": False, "operator_admin_stop_required": False,},
            {"heartbeat_limit_seconds": 3600},
            {"monitor_age_microseconds": 90_000_000},
            {"monitor_age_seconds": 90},
            {"heartbeat_limit_seconds": True},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(ResearchControlError):
                    inspect_research_release(
                        self.runner, self.task_id,
                        canary_report={**report, **mutation})

    def test_canary_subsecond_staleness_cannot_be_suppressed(self):
        at_limit = dict(self.canary, monitor_age_seconds=90, monitor_age_microseconds=90_000_000)
        report = inspect_research_release(self.runner, self.task_id, canary_report=at_limit)
        self.assertEqual(report["milestones"]["canary_supervision"], "RELEASE_CANARY_OFFLINE_OBSERVATION_ONLY")
        with self.assertRaises(ResearchControlError):
            inspect_research_release(self.runner, self.task_id,
                                     canary_report=dict(at_limit, monitor_age_microseconds=90_000_001))

    def test_top_level_release_includes_acceptance_and_stays_blocked(self):
        result = inspect_production_release_gate(
            self.runner, self.task_id, {},
            {"max_calls": 1, "max_reported_tokens": 1000,
             "failover": "manual"},
            config_source="builtin_offline_defaults",)
        self.assertIn("research_acceptance", result["components"])
        self.assertEqual(
            result["components"]["research_acceptance"]["status"],
            "RELEASE_PRODUCTION_BLOCKED",)
        self.assertFalse(result["production_authorized"])


if __name__ == "__main__":
    unittest.main()
