"""Regression contracts for simulation budget."""

from dataclasses import replace
from uuid import uuid4

from alpha_research.application.research_requests import regular_campaign_id
from alpha_research.domain.requests import RegularRequest
from alpha_research.domain.task_execution import TaskStorageError
from tests.simulation_case import SimulationCase


class SimulationBudgetTests(SimulationCase):
    def test_multi_member_group_cannot_exceed_one_expression_budget(self):
        self.scenario(budget=1)
        group = self.stage("rank(z)", "z")
        self.assertIsNone(group["charged_at"])
        self.refuse(group)
        self.assertFalse(self.posts)
        self.assertEqual(self.queue()["unresolved"], 0)

    def test_diagnostic_and_production_share_limit_before_any_excess_post(self):
        self.scenario(budget=1)
        diagnostic = self.publish("z", diagnostic=True)
        prepared = self.groups.prepare(self.grant, self.batch, diagnostic)
        self.groups.charge(self.grant, self.batch, prepared)
        self.assertIsNone(self.stage(key="second")["charged_at"])
        self.assertFalse(self.posts)

    def test_same_prepared_intent_is_charged_once_and_changed_request_is_rejected(self):
        row = self.charge()
        self.assertEqual(self.groups.charge(self.grant, self.batch, row)["charged_at"], row["charged_at"])
        self.refuse(row, request_sha="changed")

    def test_invalid_limits_are_rejected_before_admission(self):
        for limit in (False, 0, -1):
            with self.assertRaises(ValueError):
                RegularRequest("bound", "USA", max_simulations=limit)
        self.assertEqual(self.reader.waiting(), [])

    def test_exhausted_budget_keeps_second_group_uncharged_after_restart(self):
        self.additional_groups = {"two": "z"}
        self.scenario(budget=1)
        self.stage()
        self.reopen()
        self.assertIsNone(self.stage("z", key="two")["charged_at"])
        self.reopen()
        self.assertIsNone(self.current("two")["charged_at"])
        self.assertEqual(self.attempts(), 0)
        self.assertFalse(self.posts)

    def test_stop_before_post_does_not_spend_budget(self):
        self.scenario(budget=1)
        unit = self.publish()
        self.writer.stop(self.task, reason="before charge")
        with self.assertRaises(TaskStorageError):
            self.groups.prepare(self.grant, self.batch, unit)
        self.assertIsNone(self.current()["charged_at"])

    def test_cli_and_workbench_preserve_the_limit_in_campaign_identity(self):
        a = RegularRequest("bound", "USA", max_simulations=1)
        self.assertEqual(a.campaign_arguments()["max_simulations"], 1)
        self.assertNotEqual(regular_campaign_id(a), regular_campaign_id(replace(a, max_simulations=2)))

    def test_charged_campaign_refuses_child_without_verified_result(self):
        self.scenario(budget=1)
        first = self.stage()
        self.assertEqual(first["research_id"], self.grant.research_id)
        with self.assertRaises(TaskStorageError):
            self.schedule.open_child(
                self.grant, self.batch, result_id=uuid4(), business_id="unverified", iterations=2
            )
        self.assertEqual(self.attempts(), 0)
