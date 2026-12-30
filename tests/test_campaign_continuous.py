"""Regression contracts for campaign continuous."""

from dataclasses import replace
from unittest import TestCase

from alpha_research.application.research_requests import (
    campaign_recovery,
    regular_campaign_id,
)
from alpha_research.cli_commands.parser import build_parser
from alpha_research.domain.requests import RegularRequest
from alpha_research.domain.task_execution import TaskStorageError
from tests.campaign_case import CampaignCase
from tests.database_case import resolved


class CampaignContinuousTests(CampaignCase):
    def test_continues_after_coverage_with_unknown_slot_and_new_feedback(self):
        self.continuous_round()
        proof = self.sql(
            "SELECT ar.evidence_json(account_id,evidence_id) FROM ar.research_evidence WHERE account_id=%s AND kind='continuation_checkpoint'"
        )
        self.assertEqual(proof["completed_batch_refs"], [self.batch["batch_id"]])
        self.assertEqual(proof["next_attempts"], [2])


    def test_verified_child_can_advance_when_its_only_parent_is_pending(self):
        checkpoint = self.progress(
            recent=[dict(batch_id="child", proofs=["proof"], status="pending")], pending=["child"]
        )
        self.assertEqual(checkpoint["partial_readback_batch_refs"], ["child"])
        self.assertEqual(checkpoint["pending_batch_refs"], ["child"])

    def test_continuation_survives_an_ordinary_resume(self):
        self.assertEqual(self.restart(limit=None, continuous=True)["attempt_no"], 1)

    def test_full_unknown_allocation_does_not_produce_another_round(self):
        self.loss()
        with self.assertRaises(TaskStorageError):
            self.schedule.reserve(self.grant, batch_id="further")
        self.assertEqual(self.queue()["unresolved"], 1)

    def test_no_progress_is_not_an_infinite_failure_loop(self):
        self.change(self.continuous_round())
        self.assertEqual(self.next_denied(3).code, "NO_VERIFIED_PROGRESS")

    def test_field_child_readbacks_supply_partial_feedback(self):
        with self.assertRaisesRegex(TaskStorageError, "NO_VERIFIED_PROGRESS"):
            self.progress(recent=[dict(batch_id="not-confirmed", proofs=[], status="pending")])


class ContinuousBoundaryTests(CampaignCase):
    def test_request_and_workbench_preserve_continuous_flag(self):
        request = RegularRequest("continue", "USA", continuous=True)
        self.assertTrue(request.campaign_arguments()["continuous"])
        self.assertEqual(self.register(resolved(request))["status"], "queued")


class ContinuousRequestTests(TestCase):
    def test_resolver_keeps_campaign_identity_when_enabling_continuation(self):
        r = RegularRequest("cont", "USA")
        self.assertEqual(regular_campaign_id(r), regular_campaign_id(replace(r, continuous=True)))

    def test_resume_action_carries_explicit_enablement(self):
        parser = build_parser()
        for flags, action in (([], "resume"), (["--continuous"], "continue"), (["--attribution-only"], "attribution")):
            with self.subTest(action=action):
                args = parser.parse_args(["run-campaign", "--resume-campaign", "original", *flags])
                self.assertIsNone(args.ppa)
                self.assertEqual(campaign_recovery(args), dict(task_id="original", workflow="regular",
                                                                mode="campaign", command=action))
