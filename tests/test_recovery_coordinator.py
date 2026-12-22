"""Regression contracts for recovery coordinator."""

from tests.campaign_case import CampaignCase


class RecoveryCoordinatorTests(CampaignCase):
    def test_retry_retires_only_a_provably_unsubmitted_draft(self):
        packet = self.unsent()
        self.assertEqual(self.retry(packet)["attempt_status"], "SUBMITTED")
        self.refuse(packet)

    def test_unspecified_campaign_attempts_all_d1_datasets_with_budget_one_each(self):
        rows = self.rotations(("demo", "b", "c"), limit=1)
        self.assertEqual({r["dataset_id"] for r in rows}, {"demo", "b", "c"})
        self.assertTrue(all(r["round_no"] == 1 for r in rows))

    def test_campaign_records_failed_attempt_and_continues_to_next_dataset(self):
        self.plan(("demo", "other"))
        first = self.reserve()
        self.change(first)
        self.assertNotEqual(first["dataset_id"], self.reserve(2)["dataset_id"])

    def test_controlled_campaign_pauses_on_model_or_ledger_failure_without_draining_schedule(self):
        self.pending_model()
        self.assertEqual(self.occupied(), 2)

    def test_independent_campaign_isolates_model_failure_but_not_global_ledger_failure(self):
        self.open_first(datasets=("demo", "other"))
        self.change(self.batch, "pending", "model")
        self.assertEqual(self.reserve(2)["round_no"], 1)

    def test_campaign_keeps_active_reservation_after_possible_post(self):
        self.blocked()
        self.assertEqual(self.occupied(), 2)
        self.assertEqual(self.again()["attempt_status"], "UNKNOWN")

    def test_unavailable_catalog_scope_does_not_block_other_verified_combinations(self):
        self.plan(("demo", "other"), universes=("TOP", "ALT"))
        bad = self.reserve()
        self.change(bad, "failed", "catalog unavailable")
        self.assertNotEqual(self.reserve(2)["dataset_id"], bad["dataset_id"])

    def test_campaign_keeps_running_with_bad_batch_receipt_and_failed_projection(self):
        self.open_first(datasets=("demo", "other"))
        self.change(self.batch, "pending", "incomplete receipt")
        self.assertEqual(len(self.page()["datasets"]), 2)
        self.assertEqual(self.reserve(2)["dataset_id"], "other")

    def test_controlled_campaign_records_partial_coverage_with_incomplete_receipt(self):
        self.open_first()
        self.change(self.batch, "pending", "incomplete")
        self.next_denied()
        self.assertEqual(self.page()["rows"][0]["status"], "pending")

    def test_regular_recovery_is_journaled_and_idempotent(self):
        self.submit()
        self.complete()
        expected = self.again()
        self.reopen()
        self.assertEqual(self.again(), expected)
        self.assertEqual(self.results(), 1)

    def test_read_back_regular_finishes_missing_saved_results(self):
        self.submit()
        self.complete()
        self.reopen()
        self.assertEqual(self.again()["results"][0]["alpha_id"], "AA")

    def test_failed_recovery_is_blocked_and_never_replayed(self):
        packet = self.crash("receipt")
        self.reopen()
        self.refuse(packet)
        self.assertEqual(len(self.posts), 1)

    def test_other_research_cannot_use_recovery_lease(self):
        self.wrong_lease(research_id="outside")

    def test_task_recovery_reconciles_only_with_coordinator_receipt(self):
        packet = self.crash("receipt")
        self.assertEqual(self.late(packet)["attempt_status"], "SUBMITTED")

    def test_regular_task_recovery_reconciles_campaign_without_starting_another_batch(self):
        row = self.restart()
        self.assertEqual(row["batch_id"], "B1")
        self.assertEqual(len(self.page()["rows"]), 1)
