"""Regression contracts for model journal replay."""

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase


class JournalReplayTests(ModelCase):
    def test_verified_replay_never_reinvokes_provider(self):
        self.route()
        self.assertFalse(self.replay()["new_reservation"])

    def test_intent_is_durable_before_model_invocation(self):
        self.route()

        def check(request, cid):
            ticket = self.reopen().lookup(self.grant.research_id, self.position)
            self.assertEqual((ticket["call_id"], ticket["status"]), (cid, "IN_FLIGHT"))
            return self.response

        self.invoke(check)

    def test_non_object_decision_is_persisted_as_an_error(self):
        self.route()
        ticket = self.reserve()
        with self.assertRaises(ValueError):
            ProviderResponse.create([])
        self.model.settle(ticket, error_code="NON_OBJECT_DECISION")
        self.assertEqual(self.model.read(ticket)["response"]["error_code"], "NON_OBJECT_DECISION")

    def test_inconsistent_terminal_status_rejects_replay(self):
        self.route()
        ticket = self.replay()
        with self.assertRaises(TaskStorageError):
            self.model.settle(ticket, error_code="TIMEOUT")
        self.assertEqual(self.model.read(ticket)["ticket"]["status"], "OK")

    def test_in_flight_audit_can_reconcile_persisted_response_without_retry(self):
        self.route()
        ticket = self.reserve()
        self.model.settle(ticket, response=self.response)
        self.assertFalse(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["new_reservation"])

    def test_journal_is_only_session_history_owner(self):
        self.route()
        ticket = self.replay()
        self.assertEqual(ticket["session_id"], self.request.identity.session_id)
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM ar.model_call WHERE account_id=%s AND session_id=%s",
                ticket["session_id"],
            ),
            1,
        )

    def test_reopening_preserves_batch_and_ticket(self):
        self.route()
        ticket = self.replay()
        self.assertEqual(self.reserve(model=self.reopen()), ticket)
        self.assertEqual(ticket["batch_id"], self.batch["batch_id"])

    def test_later_reservation_cannot_redirect_previous_ticket(self):
        self.route()
        ticket = self.replay()
        saved = self.model.read(ticket)
        self.reserve("second")
        self.assertEqual(self.reopen().read(ticket), saved)

    def test_repeated_replay_retains_one_response_record(self):
        self.route()
        ticket = self.replay(times=4)
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND owner_id=%s AND kind='model_response'",
                ticket["call_id"],
            ),
            1,
        )
