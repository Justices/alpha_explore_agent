"""Regression contracts for execution proposal."""


from alpha_research.errors import ResearchControlError
from tests.grant_case import GrantCase


class ExecutionProposalTests(GrantCase):
    def test_proposal_pins_task_identity_and_never_authorizes_external_calls(self):
        claims=self.preview()["fixed_claims"]
        self.assertEqual(claims["task_id"],self.task_id)
        self.assertFalse(claims["allow_brain_simulation"])
        self.assertFalse(self.preview()["permission_to_dispatch"])

    def test_reject_modified_proposal_and_task(self):
        self.deny(proposal_sha256="f"*64)
        self.deny(task_id="7"*32)

    def test_non_created_task_and_budget_not_admitted(self):
        self.runner.stop(self.task,reason="cancel")
        with self.assertRaises(ResearchControlError):
            self.preview()
