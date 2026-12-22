"""Regression contracts for model cross instance."""


from unittest.mock import Mock

from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase


class CrossInstanceModelTests(ModelCase):
    def test_same_batch_contender_cannot_issue_duplicate_call(self):
        self.route()
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        entered, release = Event(), Event()

        def wait_for_reply(request, call_id):
            entered.set()
            self.assertTrue(release.wait(15))
            return self.response

        provider = Mock(side_effect=wait_for_reply)
        with ThreadPoolExecutor(max_workers=1) as workers:
            first = workers.submit(self.invoke, provider)
            try:
                self.assertTrue(entered.wait(10))
                with self.assertRaisesRegex(TaskStorageError, "MODEL_RECONCILIATION_REQUIRED"):
                    self.invoke(provider, model=self.reopen())
            finally:
                release.set()
            self.assertEqual(first.result(), self.invoke(provider, model=self.reopen()))
        self.assertEqual(provider.call_count, 1)

    def test_same_research_id_across_different_batches_is_serialized(self):
        self.route()
        self.reserve()
        with self.assertRaises(TaskStorageError):
            self.reserve(model=self.reopen(), batch=dict(self.batch, batch_id="second"), position="second")

    def test_different_research_ids_cannot_adopt_shared_batch_receipt(self):
        self.route()
        peer = self.competing_account()
        with self.assertRaises(TaskStorageError):
            peer.model.settle(self.reserve(), response=self.response)
        self.assertEqual(peer.totals()["calls"], 0)

    def test_two_independent_researches_and_batches_can_run_concurrently(self):
        self.route()
        peer = self.competing_account()
        calls = self.concurrent(lambda i: (self, peer)[i].reserve())
        self.assertNotEqual(calls[0]["research_id"], calls[1]["research_id"])

    def test_two_recorder_sessions_append_without_losing_batch_rows(self):
        self.route()
        other = self.reopen()
        self.replay()
        later = self.reserve("later", model=other)
        self.assertEqual(later["reservation_no"], 2)
        self.assertEqual(self.totals()["calls"], 2)

    def test_batch_binding_fails_cleanly_while_call_is_in_flight(self):
        self.route()
        self.reserve()
        with self.assertRaises(TaskStorageError):
            self.schedule.change(self.grant, self.batch, status="failed", reason="inflight")

    def test_manifest_read_merge_write_lock_rejects_competing_writer(self):
        self.route()
        ticket = self.contend(3)
        self.model.settle(ticket, response=self.response)
        with self.assertRaises(TaskStorageError):
            self.reopen().settle(ticket, error_code="CONFLICT")

    def test_interrupted_model_call_is_not_retried_by_another_recorder(self):
        self.route()
        self.interrupted(position="provider/not-returned")

    def test_short_global_audit_append_waits_for_lock_and_writes_once(self):
        self.route()
        ticket = self.reserve()
        self.locked(lambda: self.reopen().settle(ticket, response=self.response))
        self.assertEqual(self.model.read(ticket)["audit"]["call_id"], ticket["call_id"])

    def test_crash_during_response_copy_leaves_no_partial_final_file(self):
        self.route()
        self.abort_settlement("model_response")

    def test_subprocess_recognizes_batch_lock_across_process_boundary(self):
        self.route()
        ticket = self.reserve()
        self.assertFalse(self.child_receipt(ticket)["ticket"]["new_reservation"])
        self.assertEqual(self.totals()["calls"], 1)
