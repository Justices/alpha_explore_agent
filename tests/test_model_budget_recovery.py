"""Regression contracts for model budget recovery."""


from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase


class BudgetRecoveryTests(ModelCase):
    def test_batch_evidence_copy_uses_short_temporary_name(self):
        self.route()
        self.assertEqual(self.replay(position="a" * 100)["position_key"], "a" * 100)

    def test_explicit_recovery_finds_dataset_review_owner_and_is_idempotent(self):
        self.route()
        ticket = self.replay(position="dataset-review/1")
        for _ in range(2):
            self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"]), ticket)

    def test_successful_persisted_response_settles_on_replay_without_another_call(self):
        self.route()
        self.assertEqual(self.model.read(self.replay())["response"]["result"], {"selection": ["z"]})

    def test_reconciled_research_can_reserve_the_next_call(self):
        self.route()
        self.replay()
        self.assertEqual(self.reserve("field/2")["reservation_no"], 2)

    def test_error_receipt_from_real_provider_settles_without_retry(self):
        self.route()
        ticket = self.reserve()
        self.model.settle(ticket, error_code="INVALID_JSON", error_receipt=self.response.receipt)
        self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["status"], "ERROR")
        self.assertEqual(self.totals()["failed"], 1)

    def test_different_research_id_cannot_recover_other_studys_budget(self):
        self.route()
        ticket = self.replay()
        peer = self.competing_account()
        with self.assertRaises(TaskStorageError):
            peer.model.read(ticket)

    def test_saved_response_repairs_in_flight_audit_and_budget(self):
        self.route()
        ticket = self.replay()
        self.assertEqual(self.reopen().read(ticket)["audit"]["status"], "OK")
        self.assertEqual(self.totals()["in_flight"], 0)

    def test_backend_change_is_rejected_during_budget_recovery(self):
        self.route()
        ticket = self.reserve()
        other = self.reopen(dict(self.config, route_revision=2))
        with self.assertRaises(TaskStorageError):
            self.reserve(model=other)
        self.assertEqual(self.totals()["in_flight"], 1)

    def test_ledger_rejection_does_not_rewrite_in_flight_audit(self):
        self.route()
        ticket = self.reserve()
        with self.assertRaises(TaskStorageError):
            self.model.settle(dict(ticket, reservation_no=0), response=self.response)
        self.assertIsNone(self.model.read(ticket)["audit"])

    def test_partial_in_flight_audit_usage_blocks_reconciliation(self):
        self.route()
        ticket = self.reserve()
        with self.assertRaises(ValueError):
            self.model.settle(ticket, response=ProviderResponse.create({}, usage={"input_tokens": -1}))
        self.assertEqual(self.totals()["in_flight"], 1)

    def test_crash_before_terminal_manifest_sync_uses_global_response_once(self):
        self.route()
        ticket = self.replay()
        self.assertEqual(self.child_receipt(ticket), self.model.read(ticket))

    def test_missing_response_never_settles_ledger_or_reissues_model_call(self):
        self.route()
        self.assertEqual(self.interrupted()["status"], "IN_FLIGHT")

    def test_recorded_usage_conflict_does_not_settle_budget(self):
        self.route()
        ticket = self.replay()
        with self.assertRaises(TaskStorageError):
            self.model.settle(ticket, response=ProviderResponse.create(self.response.decision, usage={"input_tokens": 8}))
        self.assertEqual(self.totals()["reported_input"], 7)

    def test_unknown_operator_acknowledgement_is_terminal(self):
        self.route()
        ticket = self.interrupted(confirm=True)
        with self.assertRaises(TaskStorageError):
            self.model.settle(ticket, response=self.response)

    def test_verified_reconciliation_cannot_change_settled_identity_or_usage(self):
        self.route()
        ticket = self.replay()
        before = self.totals()
        with self.assertRaises(TaskStorageError):
            self.model.settle(dict(ticket, session_id="0"*32), response=self.response)
        self.assertEqual(self.totals(), before)

    def test_unverified_gap_still_blocks_new_calls(self):
        self.route()
        self.interrupted(position="recovery/gap")
        self.assertTrue(self.cli("budget")["blocked"])
