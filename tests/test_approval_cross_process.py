"""Regression contracts for approval cross process."""


from tests.grant_case import GrantCase


class CrossProcessApprovalTests(GrantCase):
    def test_two_processes_same_task_different_ids_only_one_reserves(self):
        self.consume_in_children()

    def test_hard_process_exit_after_canonical_claim_blocks_both_identities(self):
        self.consume_in_children(crash=True)
