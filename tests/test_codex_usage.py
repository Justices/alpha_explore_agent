"""Regression contracts for codex usage."""


from tests.model_case import ModelCase


class CodexUsageTests(ModelCase):
    def test_real_cumulative_sequence_counts_once_after_restart(self):
        proof = self.usage_proof(((100, 12), (165, 25), (190, 35)))
        self.corrected(proof)
        self.assertEqual(self.totals()["calls"], 3)

    def test_legacy_resumed_thread_without_baseline_blocks_before_call(self):
        proof = self.usage_proof()
        proof["calls"].pop(0)
        self.reject_correction(proof)

    def test_duplicate_call_and_thread_mismatch_block(self):
        proof = self.usage_proof()
        self.reject_correction(dict(proof, thread_id="unrelated"))
        proof["calls"][1] = proof["calls"][0]
        self.reject_correction(proof)

    def test_decreasing_counter_blocks_later_calls(self):
        self.reject_correction(self.usage_proof(((12, 8), (11, 9))))

    def test_incomplete_usage_blocks_instead_of_losing_known_baseline(self):
        proof = self.usage_proof()
        del proof["native_usage_events"][1]["output_tokens"]
        self.reject_correction(proof)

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

    def test_saved_response_replay_settles_and_confirms_usage_once(self):
        self.route()
        self.replay(times=2)
        self.assertEqual(self.totals()["reported_output"], 2)

    def test_unbound_scope_call_can_be_reconciled_without_provider_retry(self):
        self.route()
        ticket = self.replay(position="select_scope")
        self.assertEqual(self.cli("reconcile-saved", "--call-id", ticket["call_id"])["status"], "OK")

    def test_unbound_recovery_rejects_usage_that_differs_from_counter_delta(self):
        proof = self.usage_proof()
        proof["native_usage_events"][-1]["input_tokens"] += 1
        self.reject_correction(proof)
