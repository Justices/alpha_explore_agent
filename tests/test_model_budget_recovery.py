"""Model budget recovery."""

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase


class BudgetRecoveryTests(ModelCase):
    def test_explicit_recovery_finds_dataset_review_owner_and_is_idempotent(self):
        self.route()
        ticket = self.replay(position="dataset-review/1")
        for _ in range(2):
            self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"]), ticket)

    def test_invalid_json_error_receipt_is_terminal_on_reconcile(self):
        self.route()
        ticket = self.reserve()
        self.model.settle(ticket, error_code="INVALID_JSON", error_receipt=self.response.receipt)
        self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["status"], "ERROR")
        self.assertEqual(self.totals()["failed"], 1)

    def test_other_account_cannot_read_or_settle_pending_or_completed_ticket(self):
        self.route()
        peer = self.competing_account()
        ticket = self.reserve()
        with self.assertRaises(TaskStorageError):
            peer.model.read(ticket)
        with self.assertRaises(TaskStorageError):
            peer.model.settle(ticket, response=self.response)
        self.assertEqual(peer.totals()["calls"], 0)
        self.assertEqual(self.totals()["in_flight"], 1)
        self.model.settle(ticket, response=self.response)
        with self.assertRaises(TaskStorageError):
            peer.model.read(self.reserve())

    def test_backend_change_is_rejected_during_budget_recovery(self):
        self.route()
        self.reserve()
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

    def test_separate_process_reads_the_same_settled_receipt(self):
        self.route()
        ticket = self.replay()
        self.assertEqual(self.child_receipt(ticket), self.model.read(ticket))

    def test_interrupted_call_has_no_response_or_audit_and_blocks_budget(self):
        self.route()
        ticket = self.interrupted(position="recovery/gap")
        self.assertEqual(ticket["status"], "IN_FLIGHT")
        saved = self.model.read(ticket)
        self.assertIsNone(saved["response"])
        self.assertIsNone(saved["audit"])
        self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["status"], "IN_FLIGHT")
        budget = self.cli("budget")
        self.assertEqual(budget["in_flight"], 1)
        self.assertTrue(budget["blocked"])

    def test_unknown_operator_acknowledgement_is_terminal(self):
        self.route()
        ticket = self.interrupted(confirm=True)
        self.assertEqual(ticket["status"], "UNKNOWN")
        totals = self.totals()
        self.assertEqual((totals["failed"], totals["unknown"]), (0, 1))
        self.assertTrue(self.cli("budget")["blocked"])
        with self.assertRaises(TaskStorageError):
            self.model.settle(ticket, response=self.response)

    def test_conflicting_identity_usage_or_error_cannot_replace_saved_decision(self):
        self.route()
        ticket = self.replay()
        before = self.totals()
        self.assertEqual(before["reported_input"], 7)
        for changed, kwargs in (
            (dict(ticket, session_id="0" * 32), {"response": self.response}),
            (ticket, {"response": ProviderResponse.create(self.response.decision, usage={"input_tokens": 8})}),
            (ticket, {"error_code": "TIMEOUT"}),
        ):
            with self.subTest(session=changed["session_id"], data=tuple(kwargs)):
                with self.assertRaises(TaskStorageError):
                    self.model.settle(changed, **kwargs)
                self.assertEqual(self.model.read(ticket)["ticket"]["status"], "OK")
                self.assertEqual(self.totals(), before)
