"""Regression contracts for terminal simulation capacity."""


from unittest.mock import patch

from alpha_research.integrations.brain.common import PlatformError
from tests.simulation_case import SimulationCase


class TerminalSimulationCapacityTests(SimulationCase):
    def test_all_children_terminal_release_slot_preserving_every_original_record(self):
        self.children(first="ERROR",second="ERROR",parent="ERROR")
        packet=self.again()
        self.assertEqual(packet["attempt_status"],"TERMINAL_FAILURE")
        self.assertEqual(len(packet["observation"]["members"]),2)
        self.assertEqual(self.results(),0)

    def test_mixed_completed_and_failed_children_release_occupancy_only(self):
        self.children()
        self.assertEqual(self.again()["attempt_status"],"TERMINAL_FAILURE")
        self.assertEqual(self.results(),0)
        self.assertEqual(self.queue()["unresolved"],0)

    def test_failed_child_of_completed_parent_requires_all_sibling_receipts(self):
        self.children("RUNNING","ERROR")
        self.assertEqual(self.again()["attempt_status"],"SUBMITTED")
        self.reads["/simulations/first"]["status"]="COMPLETE"
        self.assertEqual(self.again()["attempt_status"],"TERMINAL_FAILURE")

    def test_incomplete_or_mismatched_children_keep_occupancy(self):
        self.children()
        self.reads["/simulations/one"]["children"].pop()
        self.assertEqual(self.again()["attempt_status"],"SUBMITTED")
        self.assertEqual(self.queue()["submitted"],1)

    def test_unknown_post_or_invalid_digests_never_free_capacity(self):
        packet=self.loss()
        self.refuse(packet,request_sha="a"*64)
        self.assertEqual(self.occupied(),2)

    def test_missing_or_outside_failure_evidence_keeps_occupancy(self):
        self.children()
        self.reads["/simulations/one"]["children"]=["first","first"]
        with self.assertRaises(PlatformError):
            self.again()
        self.assertEqual(self.current()["attempt_status"],"SUBMITTED")

    def test_request_drift_cannot_use_prior_terminal_proof(self):
        row=self.terminal()
        self.refuse(row,request_sha="0"*64)
        self.assertEqual(self.again()["observation"],row["observation"])

    def test_later_failed_get_does_not_forget_already_verified_terminal_evidence(self):
        row=self.terminal()
        with patch.object(self.client,"request",side_effect=AssertionError("unexpected GET")):
            self.assertEqual(self.again(),row)

    def test_first_verified_terminal_timestamp_is_bound_and_preserved_on_later_read_failure(self):
        row=self.terminal()
        self.reopen()
        self.assertEqual(self.current(),row)
        self.assertEqual(self.attempts(),1)
