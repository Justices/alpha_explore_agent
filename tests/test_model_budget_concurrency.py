"""Model budget concurrency."""

from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase


class BudgetConcurrencyTests(ModelCase):
    def test_reservation_waits_for_short_ledger_transaction(self):
        self.route()
        ticket = self.locked(self.reserve)
        self.assertEqual(ticket["reservation_no"], 1)

    def test_two_contenders_cannot_overlap_an_unresolved_attempt(self):
        self.route()
        ticket = self.contend(2)
        with self.assertRaises(TaskStorageError):
            self.reserve("next")
        self.assertEqual(self.model.read(ticket)["ticket"]["status"], "IN_FLIGHT")

    def test_settlement_waits_for_database_transaction(self):
        self.route()
        ticket = self.reserve()
        done = self.locked(lambda: self.model.settle(ticket, response=self.response))
        self.assertEqual(done["status"], "OK")
        self.assertEqual(self.totals()["in_flight"], 0)

    def test_unrelated_research_remains_live_when_other_ledger_busy(self):
        self.route()
        peer = self.competing_account()
        with self.admin.transaction():
            self.admin.execute(
                "SELECT 1 FROM ar.research_run WHERE account_id=%s FOR UPDATE", (self.account,)
            )
            self.assertTrue(peer.reserve()["new_reservation"])
        self.assertEqual(self.totals()["calls"], 0)

    def test_ledger_lock_timeout_preserves_state_without_new_reservation(self):
        self.route()
        from alpha_research.application.task_composition import open_database_calls

        env = dict(self.env)
        env["ALPHA_RESEARCH_DB_MODEL_DSN"] += " options='-c lock_timeout=100ms'"
        with (
            self.admin.transaction(),
            open_database_calls(configuration=self.config, environment=env) as model,
        ):
            self.admin.execute(
                "SELECT 1 FROM ar.research_run WHERE account_id=%s FOR UPDATE", (self.account,)
            )
            with self.assertRaises(TaskStorageError):
                self.reserve(model=model)
        self.assertEqual(self.totals()["calls"], 0)

    def test_invalid_identity_cannot_poison_durable_ledger(self):
        self.route()
        with self.assertRaises(ValueError):
            self.reserve(" ")
        self.assertEqual(self.reserve()["reservation_no"], 1)

    def test_reconcile_is_idempotent_under_concurrent_contenders(self):
        self.route()
        ticket = self.reserve()
        results = self.concurrent(lambda i: self.model.settle(ticket, response=self.response))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.totals()["reported_input"], 7)

    def test_concurrent_reservations_leave_one_in_flight(self):
        self.route()
        self.contend(4)
        self.assertEqual(self.totals()["in_flight"], 1)

    def test_child_process_reads_in_flight_ticket_after_lock_release(self):
        self.route()
        ticket = self.locked(self.reserve)
        self.assertEqual(self.child_receipt(ticket)["ticket"]["status"], "IN_FLIGHT")
