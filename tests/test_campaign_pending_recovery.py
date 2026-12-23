"""Regression contracts for campaign pending recovery."""

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.workflows.regular.campaign.contracts import completed_item_indexes
from tests.campaign_case import CampaignCase


class CampaignPendingRecoveryTests(CampaignCase):
    def test_unknown_batch_keeps_reservation_but_independent_scopes_continue(self):
        self.open_first(datasets=("demo", "other"))
        self.change(self.batch, "pending")
        self.assertNotEqual(self.reserve(2)["combination_id"], self.batch["combination_id"])

    def test_resume_settles_original_budget_once_without_new_batches(self):
        resumed = self.restart()
        self.change(resumed)
        self.next_denied()
        self.assertEqual(len(self.page()["rows"]), 1)

    def test_no_new_model_batch_when_unknowns_use_all_capacity(self):
        self.additional_groups = {"extra": "z"}
        self.scenario(slots=1)
        self.groups.submit(self.grant, self.stage())
        self.refuse(self.stage("z", key="extra"))
        self.assertEqual(self.attempts(), 1)

    def test_integrity_error_still_blocks_campaign(self):
        self.open_first()
        with self.assertRaises(TaskStorageError):
            self.dispatch(self.grant, self.first, self.version, fields=("z", "a"))

    def test_model_failure_during_generation_does_not_claim_unknown_post(self):
        model, req, task, grant, batch = self.model_session()
        ticket = model.reserve(grant, batch, req, position="planning")
        model.settle(ticket, error_code="FAILURE")
        self.assertEqual(self.attempts(), 0)
        self.assertEqual(self.reader.model_totals(task["task_id"])["failed"], 1)

    def test_platform_execution_failure_has_actionable_safe_reason(self):
        self.terminal("sensitive platform error")
        self.assertNotIn("sensitive platform error", str(self.reader.report("tasks")))

    def test_persistent_connection_failure_does_not_burn_other_batches(self):
        row = self.unsent()
        self.assertEqual(self.current()["intent_id"], row["intent_id"])
        self.assertEqual(len(self.reader.batches(self.task["task_id"])["rows"]), 1)

    def test_reopened_campaign_advances_to_second_round_after_settlement(self):
        old = self.restart(limit=2)
        self.change(old)
        self.assertEqual(self.reserve(2)["round_no"], 2)

    def test_crash_after_pending_activation_keeps_exact_batch_binding(self):
        resumed = self.restart()
        with self.assertRaises(TaskStorageError):
            self.schedule.redispatch(self.grant, self.batch, dispatch_id="second-owner")
        self.assertEqual(resumed["batch_id"], "B1")

    def test_pending_batches_are_unresolved_in_budget_limited_outcome(self):
        self.open_first()
        self.change(self.batch, "pending")
        self.assertEqual(self.page()["rows"][0]["status"], "pending")
        self.next_denied()

    def test_bound_probe_only_batch_resumes_original_diagnostic_intent(self):
        self.scenario()
        row = self.publish("z", diagnostic=True)
        self.assertEqual(row["kind"], "diagnostic")
        self.reopen()
        self.assertEqual(self.current()["unit_id"], row["unit_id"])

    def test_completed_round_does_not_hide_pending_round_in_same_scope(self):
        self.assertEqual(
            completed_item_indexes(
                {
                    "items": [{"dataset_id": "demo"}],
                    "completed": [{"item_index": 0}],
                    "pending_batches": [{"item_index": 0}],
                }
            ),
            set(),
        )
