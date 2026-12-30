"""Regression contracts for model journal replay."""

from alpha_research.agents.model_contracts import ProviderResponse
from tests.model_case import ModelCase


class JournalReplayTests(ModelCase):
    def test_intent_is_durable_before_model_invocation(self):
        self.route()

        def check(request, cid):
            ticket = self.reopen().lookup(self.grant.research_id, self.position)
            self.assertEqual((ticket["call_id"], ticket["status"]), (cid, "IN_FLIGHT"))
            self.assertEqual(self.totals()["in_flight"], 1)
            return self.response

        self.invoke(check)
        self.assertEqual(self.totals()["in_flight"], 0)

    def test_non_object_decision_is_persisted_as_an_error(self):
        self.route()
        ticket = self.reserve()
        with self.assertRaises(ValueError):
            ProviderResponse.create([])
        self.model.settle(ticket, error_code="NON_OBJECT_DECISION")
        self.assertEqual(self.model.read(ticket)["response"]["error_code"], "NON_OBJECT_DECISION")

    def test_in_flight_audit_can_reconcile_persisted_response_without_retry(self):
        self.route()
        ticket = self.reserve()
        self.model.settle(ticket, response=self.response)
        self.assertFalse(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["new_reservation"])

    def test_replay_keeps_one_call_response_audit_and_budget_charge(self):
        self.route()
        ticket = self.replay(times=5)
        self.assertFalse(ticket["new_reservation"])
        self.assertEqual(ticket["session_id"], self.request.identity.session_id)
        self.assertEqual(ticket["batch_id"], self.batch["batch_id"])
        self.assertEqual(self.reserve(model=self.reopen()), ticket)
        saved = self.reopen().read(ticket)
        self.assertEqual(saved["response"]["result"], {"selection": ["z"]})
        self.assertEqual(saved["audit"]["status"], "OK")
        self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["status"], "OK")
        budget = self.cli("budget")
        self.assertEqual((budget["attempts"], budget["reported_tokens"]), (1, 9))
        totals = self.totals()
        self.assertEqual((totals["in_flight"], totals["reported_input"], totals["reported_output"]), (0, 7, 2))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.model_call WHERE account_id=%s AND session_id=%s",
                                  ticket["session_id"]), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='model_audit'"), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s "
                                  "AND owner_id=%s AND kind='model_response'", ticket["call_id"]), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.simulation_intent WHERE account_id=%s"), 0)
        self.assertEqual(list(self.root.iterdir()), [])
