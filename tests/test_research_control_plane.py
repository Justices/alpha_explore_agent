"""Regression contracts for research control plane."""


from uuid import uuid4

from alpha_research.errors import ResearchControlError
from tests.grant_case import GrantCase


class ResearchControlPlaneTests(GrantCase):
    def test_fresh_unstarted_task_has_explicit_research_blocker(self):
        self.assertEqual(self.ready()["status"],"RESEARCH_LIVE_BLOCKED")
        self.assertIn("RESEARCH_ONLY_GRANT_NOT_INDEPENDENTLY_PROVISIONED",self.ready()["blockers"])

    def test_integrated_offline_workflow_updates_status_without_consuming_simulation(self):
        before=self.runner.load(self.task_id)["budget"]
        self.verify()
        self.sdk()
        self.assertEqual(self.runner.load(self.task_id)["budget"],before)

    def test_damaged_terminal_journal_requires_reconciliation(self):
        with self.assertRaises(ResearchControlError):
            self.release(remote_reconciliation={"status":"complete","permission_to_dispatch":True})

    def test_pending_model_attempt_forces_reconciliation(self):
        ledger=self.spend()
        ledger.initialize_schema()
        self.reserve(ledger)
        ledger.mark_unknown("e"*32)
        self.assertEqual(ledger.snapshot()["by_status"],{"UNKNOWN":1})
        self.assertFalse(self.release()["automatic_retry_allowed"])

    def test_manifest_without_verified_model_chain_is_not_authorization_ready(self):
        self.assertFalse(self.preview()["model_call_authorized"])
        self.assertFalse(self.release()["all_four_evidence_audits_supplied"])

    def test_orphan_completed_model_attempt_requires_reconciliation(self):
        with self.assertRaises(ResearchControlError):
            self.release(grant_ledger={"task_id":self.task_id,"status":"OK"})

    def test_terminal_preparation_without_model_and_manifest_fails_closed(self):
        report=self.release()
        self.assertTrue(all(v=="NOT_SUPPLIED" for v in report["components"].values()))
        self.assertFalse(report["production_authorized"])

    def test_unrecognized_or_cross_task_component_verdict_fails_closed(self):
        with self.assertRaises(ResearchControlError):
            self.release(driver_session={"task_id":uuid4().hex,"status":"DRIVER_SESSION_SIGNATURE_VERIFIED_AUDIT_ONLY"})

    def test_live_plan_must_prove_negative_permission_and_scope(self):
        self.assertFalse(self.sdk()["model_call_authorized"])
        self.deny(scope=dict(self.claims["scope"],delay=0))

    def test_release_status_rejects_positive_or_malformed_child_report(self):
        for invalid in (True,{"production_authorized":True}):
            with self.assertRaises(ResearchControlError):
                self.production(canary_report=invalid)

    def test_cli_one_command_never_builds_gateway_or_model(self):
        before=self.runner.load(self.task_id)
        report=self.production()
        self.assertFalse(report["brain_invoked"])
        self.assertFalse(report["provider_invoked"])
        self.assertEqual(self.runner.load(self.task_id),before)
