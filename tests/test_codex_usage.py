"""Regression contracts for codex usage."""

from tests.model_case import ModelCase


class CodexUsageTests(ModelCase):
    def test_invalid_decision_still_charges_observed_tokens(self):
        self.route()
        ticket = self.reserve()
        self.model.settle(ticket, error_code="INVALID_DECISION", error_receipt=self.response.receipt)
        self.assertEqual(self.totals()["reported_input"], 7)
        self.assertEqual(self.totals()["failed"], 1)

    def test_receipt_failure_after_usage_write_blocks_another_provider_call(self):
        self.route()
        ticket = self.reserve()
        with self.assertRaises(ValueError):
            self.model.settle(ticket, response=self.response, error_code="CONFLICT")
        self.interrupted()

    def test_unbound_scope_call_can_be_reconciled_without_provider_retry(self):
        self.route()
        ticket = self.replay(position="select_scope")
        self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["status"], "OK")
