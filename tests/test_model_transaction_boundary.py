"""Regression contracts for model transaction boundary."""

from unittest.mock import Mock

from tests.model_case import ModelCase


class ModelTransactionBoundaryTests(ModelCase):
    def test_interrupted_reservation_rolls_back_evidence_and_budget(self):
        self.route()
        self.abort_reservation()
        self.assertEqual(self.totals()["in_flight"], 0)
        self.assertFalse(self.cli("budget")["blocked"])
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='model_context'"
            ),
            0,
        )

    def test_orphan_reservation_reports_call_id_without_implicit_settlement(self):
        self.route()
        ticket = self.interrupted()
        self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["status"], "IN_FLIGHT")

    def test_interrupted_model_call_has_no_audit_receipt(self):
        self.route()
        ticket = self.interrupted(position="before-audit")
        self.assertIsNone(self.model.read(ticket)["audit"])

    def test_interrupted_response_write_rolls_back_settlement(self):
        self.route()
        self.abort_settlement("model_response")

    def test_interrupted_audit_write_rolls_back_settlement(self):
        self.route()
        self.abort_settlement("model_audit")

    def test_crash_after_model_before_response_durable_keeps_unknown(self):
        self.route()
        provider = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.invoke(provider)
        self.interrupted()
        self.assertEqual(provider.call_count, 1)

    def test_sealed_response_recovers_unsettled_budget_without_new_call(self):
        self.route()
        ticket = self.replay()
        self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["status"], "OK")
        self.assertEqual(self.totals()["reported_output"], 2)

    def test_unsealed_valid_looking_response_never_settles_budget(self):
        self.route()
        ticket = self.reserve()
        with self.assertRaises(ValueError):
            self.model.settle(ticket, response={"result": "ok"})
        self.assertEqual(self.totals()["in_flight"], 1)
