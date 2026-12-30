"""Regression contracts for campaign coverage."""

from tests.campaign_case import CampaignCase


class CampaignCoverageTests(CampaignCase):
    def test_failed_catalog_scope_leaves_other_combinations_eligible(self):
        self.plan(("demo", "other"), universes=("TOP", "ALT"))
        bad = self.reserve()
        self.change(bad, "failed", "catalog unavailable")
        self.assertNotEqual(self.reserve(2)["dataset_id"], bad["dataset_id"])

    def test_missing_receipt_keeps_future_combinations_unexamined(self):
        items=self.plan(universes=("TOP","ALT"),limit=2)
        self.assertEqual(len(items),2)
        self.reserve()
        self.assertEqual(len(self.page()["rows"]),1)
        self.next_denied()

    def test_dataset_budget_exhaustion_is_independent_of_another_dataset_pause(self):
        rows=self.rotations(limit=1)
        self.assertNotEqual(rows[0]["combination_id"],rows[1]["combination_id"])
        self.assertEqual([x["expected_visits"] for x in self.page()["datasets"]],[1,1])

    def test_partial_result_with_spent_batch_budget_retains_budget_reason(self):
        self.plan()
        self.change(self.reserve())
        self.next_denied()
        self.assertEqual(self.page()["rows"][0]["status"],"failed")

    def test_user_stop_does_not_claim_budget_exhaustion(self):
        stopped=self.stopped()
        self.assertEqual(self.finish(stopped,"stopped")["stop_reason"],"user stop")

    def test_simultaneous_reservations_use_distinct_dataset_combinations(self):
        self.plan(("demo", "second"), limit=2)
        first = self.reserve()
        second = self.reserve(2)
        self.assertNotEqual(first["combination_id"], second["combination_id"])
        self.assertEqual(second["round_no"], 1)
        self.assertEqual(self.reader.inspect(self.task["task_id"])["session_status"], "running")
