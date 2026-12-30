"""Real task state and explicit fail-closed release boundaries."""

import json
from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.errors import ResearchControlError
from tests.grant_case import GrantCase


class ReleaseGateOfflineTests(GrantCase):
    def test_fresh_task_has_no_live_read_or_dispatch_authority(self):
        before = self.runner.load(self.task_id)
        ready = self.ready()
        self.assertEqual(ready["scope"]["region"], "USA")
        self.assertEqual(ready["status"], "RESEARCH_LIVE_BLOCKED")
        self.assertIn("RESEARCH_ONLY_GRANT_NOT_INDEPENDENTLY_PROVISIONED", ready["blockers"])
        for flag in ("brain_read_authorized", "model_call_authorized", "permission_to_dispatch"):
            self.assertFalse(ready[flag])
        self.verify()
        self.sdk()
        report = self.production()
        self.assertEqual(report["status"], "PRODUCTION_BLOCKED")
        self.assertEqual(report["components"]["simulation_recovery"]["status"], "NO_ATTEMPT")
        for flag in ("brain_invoked", "provider_invoked", "brain_simulation_authorized", "production_authorized"):
            self.assertFalse(report[flag])
        public = json.dumps(report).lower()
        for key in ("api_key", "private_key", "password", "user=postgres"):
            self.assertNotIn(key, public)
        self.assertEqual(before, self.runner.load(self.task_id))

    def test_claimed_task_cannot_pass_as_unstarted(self):
        epoch = self.enterContext(self.runner.runtime("test-runtime"))
        self.runner.claim(self.task, runtime_id="test-runtime", runtime_epoch=epoch, lease=uuid4())
        self.assertFalse(self.runner.consent_snapshot(self.task_id))
        with self.assertRaises(TaskStorageError):
            self.production()

    def test_missing_or_invalid_component_reports_cannot_release(self):
        report = self.release()
        self.assertTrue(all(v == "NOT_SUPPLIED" for v in report["components"].values()))
        for flag in ("production_authorized", "all_four_evidence_audits_supplied", "canary_live_enabled"):
            self.assertFalse(report[flag])
        for name, evidence in (
            ("remote_reconciliation", {"status": "complete", "permission_to_dispatch": True}),
            ("grant_ledger", {"task_id": self.task_id, "status": "OK"}),
            ("driver_session", {"task_id": uuid4().hex, "status": "DRIVER_SESSION_SIGNATURE_VERIFIED_AUDIT_ONLY"}),
            ("model_pricing", {"evidence_sha256": "bad"}),
        ):
            with self.subTest(component=name), self.assertRaises(ResearchControlError):
                self.release(**{name: evidence})

    def test_production_rejects_unknown_evidence_and_forged_canary(self):
        for changes in (
            {"platform_read_evidence_id": uuid4().hex},
            {"canary_report": True},
            {"canary_report": {"production_authorized": True}},
        ):
            with self.subTest(changes=changes), self.assertRaises(ResearchControlError):
                self.production(**changes)
