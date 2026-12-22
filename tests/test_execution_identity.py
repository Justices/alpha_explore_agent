"""Regression contracts for execution identity."""


from alpha_research.errors import ResearchControlError
from alpha_research.state.fingerprint import fingerprint_json
from tests.grant_case import GrantCase


class ExecutionIdentityTests(GrantCase):
    def test_snapshot_reuses_existing_budget_identity_without_creating_ledger(self):
        first=self.preview()
        self.assertEqual(self.preview(),first)
        self.assertEqual(first["fixed_claims"]["model_governance_policy_sha256"],fingerprint_json(self.policy))
        self.assertEqual(self.runner.load(self.task_id)["budget"]["used"],0)

    def test_selected_role_or_budget_drift_blocks_reuse(self):
        for key,value in [("model",{}),("policy",dict(self.policy,max_calls=3))]:
            with self.assertRaises(ResearchControlError):
                self.preview(**{key:value})

    def test_reject_mock_inline_credential_and_missing_proposal(self):
        self.deny(model_profile_sha256="0"*64)
        self.deny(proposal_sha256=None)

    def test_review_receipt_must_match_persisted_selected_model_profile(self):
        self.deny(model_profile_sha256=fingerprint_json({"provider":"mock"}))

    def test_handoff_reads_same_model_ledger_after_domain_identity_binding(self):
        handoff=self.handoff()
        self.assertEqual(handoff["fixed_claims"]["model_profile_sha256"],self.claims["model_profile_sha256"])
        self.assertEqual(handoff["fixed_claims"]["max_model_calls"],2)

    def test_preparation_never_unlocks_production_execution(self):
        self.assertFalse(self.ready()["model_call_authorized"])
        self.assertFalse(self.production()["production_authorized"])
