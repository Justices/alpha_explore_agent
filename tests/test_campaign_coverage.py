"""Regression contracts for campaign coverage."""


from tests.campaign_case import CampaignCase


class CampaignCoverageTests(CampaignCase):
    def test_missing_receipt_keeps_future_combinations_unexamined(self):
        items=self.plan(universes=("TOP","ALT"),limit=2)
        self.assertEqual(len(items),2)
        self.reserve()
        self.assertEqual(len(self.page()["rows"]),1)
        self.next_denied()

    def test_other_dataset_is_unexamined_after_technical_pause(self):
        self.plan(("demo","other"))
        self.change(self.reserve())
        self.assertEqual(len(self.page()["datasets"]),2)
        self.assertEqual(len(self.page()["rows"]),1)

    def test_dataset_budget_exhaustion_is_independent_of_another_dataset_pause(self):
        rows=self.rotations(limit=1)
        self.assertNotEqual(rows[0]["combination_id"],rows[1]["combination_id"])
        self.assertEqual([x["expected_visits"] for x in self.page()["datasets"]],[1,1])

    def test_partial_result_with_spent_batch_budget_retains_budget_reason(self):
        self.plan()
        self.change(self.reserve())
        self.next_denied()
        self.assertEqual(self.page()["rows"][0]["status"],"failed")

    def test_partial_result_with_remaining_budget_is_not_budget_exhaustion(self):
        self.plan(limit=2)
        self.change(self.reserve())
        self.assertEqual(self.reserve(2)["round_no"],2)

    def test_simulation_budget_stop_has_explicit_budget_reason(self):
        self.additional_groups = {"excess": "z"}
        self.scenario(budget=1)
        self.stage()
        row=self.stage("z",key="excess")
        self.assertIsNone(row["charged_at"])
        self.assertEqual(self.attempts(),0)

    def test_user_stop_does_not_claim_budget_exhaustion(self):
        stopped=self.stopped()
        self.assertEqual(self.finish(stopped,"stopped")["stop_reason"],"user stop")

    def test_running_campaign_retains_eligible_future_work(self):
        self.plan(("demo","second"),limit=2)
        self.reserve()
        self.assertEqual(self.reserve(2)["round_no"],1)
        self.assertEqual(self.reader.inspect(self.task["task_id"])["session_status"],"running")
