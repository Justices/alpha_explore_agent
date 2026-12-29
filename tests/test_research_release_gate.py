"""Regression contracts for research release gate."""


import json
from datetime import timedelta
from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.errors import ResearchControlError
from tests.grant_case import GrantCase


class ReleaseGateOfflineTests(GrantCase):
    def test_super_release_is_blocked_even_with_valid_local_evidence(self):
        self.assertFalse(self.ready(receipt=self.receipt,trust_policy=self.operator_trust)["live_research_authorized"])
        self.assertFalse(self.production()["production_authorized"])

    def test_unstaged_fresh_super_is_preparation_not_reconciliation(self):
        r=self.production()
        self.assertEqual(r["status"],"PRODUCTION_BLOCKED")
        self.assertEqual(r["components"]["simulation_recovery"]["status"],"NO_ATTEMPT")

    def test_unexpected_intent_requires_reconciliation_not_preparation(self):
        epoch = self.enterContext(self.runner.runtime("test-runtime"))
        self.runner.claim(self.task,runtime_id="test-runtime",runtime_epoch=epoch,lease=uuid4())
        with self.assertRaises(TaskStorageError):
            self.production()

    def test_regular_alpha_production_is_independently_disabled(self):
        self.deny(workflow="regular")
        self.assertFalse(self.production()["brain_simulation_authorized"])

    def test_local_read_scope_is_reported_but_not_authority(self):
        self.assertEqual(self.ready()["scope"]["region"],"USA")
        self.assertFalse(self.ready()["brain_read_authorized"])

    def test_mismatched_or_bad_read_record_fails_closed(self):
        with self.assertRaises(ResearchControlError):
            self.production(platform_read_evidence_id=uuid4().hex)

    def test_expired_local_observation_is_not_live_proof(self):
        with self.assertRaises(ResearchControlError):
            self.verify(now=self.now+timedelta(minutes=16))
        self.assertFalse(self.release()["canary_live_enabled"])

    def test_tamper_detected_across_scope_binding_and_release(self):
        self.deny(scope=dict(self.claims["scope"],region="CHN"))
        with self.assertRaises(ResearchControlError):
            self.release(model_pricing={"evidence_sha256":"bad"})

    def test_release_gate_redacts_private_configuration(self):
        report=json.dumps(self.production())
        for key in ("api_key","private_key","password","user=postgres"):
            self.assertNotIn(key,report.lower())
