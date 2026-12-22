"""Regression contracts for streaming field recovery."""


from unittest.mock import patch

from alpha_research.integrations.brain.common import PlatformError
from tests.simulation_case import SimulationCase


class TestStreamingFieldRecovery(SimulationCase):
    def test_lost_submit_receipt_blocks_further_dispatch(self):
        row=self.crash("receipt")
        self.refuse(row)
        self.assertEqual(self.queue()["unresolved"],1)

    def test_failed_collection_is_not_collected_twice(self):
        self.terminal()
        with patch.object(self.client,"request",side_effect=AssertionError):
            self.assertEqual(self.again()["attempt_status"],"TERMINAL_FAILURE")

    def test_readback_failure_code_reaches_campaign_through_dispatcher(self):
        self.mismatch(regular="rank(a)")
        self.assertEqual(self.queue()["read_back"],0)

    def test_platform_execution_failure_is_saved_and_blocks_further_dispatch(self):
        row=self.terminal()
        self.reopen()
        self.refuse(row)
        self.assertEqual(self.current()["attempt_status"],"TERMINAL_FAILURE")

    def test_integrity_failure_dominates_mixed_collection_errors(self):
        self.children(second="COMPLETE")
        self.alphas["/alphas/Z"]["id"]="wrong"
        with self.assertRaises(PlatformError):
            self.again()
        self.assertEqual(self.results(),0)

    def test_submit_network_error_does_not_hide_integrity_error_during_drain(self):
        row=self.loss()
        self.refuse(row,intent_id="forged")
        self.assertEqual(self.queue()["unresolved"],1)

    def test_connection_outage_dominates_deferable_readback_failure(self):
        row=self.unsent()
        self.assertEqual(self.current()["attempt_status"],"PROVEN_UNSENT")
        self.assertEqual(self.retry(row)["attempt_status"],"SUBMITTED")

    def test_recovery_rejects_changed_parent_validation(self):
        row=self.submit()
        self.refuse(row,batch_id="different")
        self.assertEqual(self.current()["location"],row["location"])

    def test_missing_intent_with_execution_evidence_blocks_resume(self):
        row=self.crash("receipt")
        self.refuse(row,intent_id=None)
        self.assertEqual(len(self.posts),1)
