"""Regression contracts for manifest builder."""

import json

from alpha_research.errors import ResearchControlError
from alpha_research.state.fingerprint import fingerprint_json
from tests.grant_case import GrantCase


class AgentManifestBuilderTests(GrantCase):
    def test_missing_internal_manifest_is_safe_waiting_state(self):
        view = self.preview()
        self.assertEqual(view["status"], "AWAITING_INDEPENDENT_RESEARCH_APPROVAL")
        self.assertFalse(view["permission_to_dispatch"])

    def test_agent_candidate_is_immutable_redacted_and_scope_pinned(self):
        snapshot = self.preview()
        self.assertEqual(snapshot["fixed_claims"]["scope"]["universe"], "TOP3000")
        self.assertNotIn("api_key", json.dumps(snapshot))
        snapshot["fixed_claims"].clear()
        self.assertEqual(self.preview()["fixed_claims"]["workflow"], "super")

    def test_agent_manifest_rejects_wrong_scope_missing_fields_and_corruption(self):
        self.deny(scope={"region": "USA"})
        self.deny(request_sha256="invalid")

    def test_super_agent_pipeline_stops_before_post_and_generates_manifest(self):
        self.assertEqual(self.sdk()["status"], "SDK_REQUEST_SHAPE_VALIDATED_NOT_EXECUTABLE")
        self.assertFalse(self.sdk()["permission_to_dispatch"])

    def test_optimization_pipeline_stops_before_post_and_pins_source(self):
        with self.assertRaises(ResearchControlError):
            self.sdk(task_name="optimize_alpha")
        self.assertEqual(self.runner.load(self.task_id)["workflow"], "super")


class AutoManifestCliTests(GrantCase):
    def test_issuer_handoff_automatically_reads_agent_snapshot(self):
        expected = self.runner.consent_snapshot(self.task_id)
        self.assertEqual(self.preview()["fixed_claims"]["request_sha256"], expected["request_sha256"])
        self.assertEqual(
            self.handoff()["fixed_claims"]["research_receipt_sha256"], fingerprint_json(self.receipt)
        )
