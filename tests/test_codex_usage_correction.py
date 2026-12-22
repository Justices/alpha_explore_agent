"""Regression contracts for codex usage correction."""


from alpha_research.agents.model_contracts import ProviderResponse
from tests.model_case import ModelCase


class UsageCorrectionTests(ModelCase):
    def test_verified_correction_is_idempotent_and_old_response_still_replays(self):
        proof = self.usage_proof()
        self.corrected(proof)
        first = self.reserve()
        self.assertFalse(first["new_reservation"])
        self.assertEqual(self.model.read(first)["response"]["token_in"], 7)

    def test_corrected_usage_can_exceed_legacy_threshold_without_blocking(self):
        self.corrected(self.usage_proof(((4096, 3), (6011, 13))))
        self.assertTrue(self.reserve("field/3")["new_reservation"])

    def test_unmatched_native_usage_does_not_change_ledger_or_seed_thread(self):
        proof = self.usage_proof()
        proof["calls"][0]["record_sha256"] = "0" * 64
        self.reject_correction(proof)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.usage_correction WHERE account_id=%s"), 0)

    def test_interrupted_seed_keeps_calls_blocked_until_idempotent_completion(self):
        proof = self.usage_proof()
        ticket = self.reserve("field/3")
        self.reject_correction(proof)
        self.model.settle(ticket, response=ProviderResponse.create({"next": True}))
        self.corrected(proof)

    def test_interrupted_overlay_does_not_allow_counter_to_skip_usage(self):
        proof = self.usage_proof()
        self.reject_correction(dict(proof, native_usage_events=proof["native_usage_events"][:-1]))
        self.corrected(proof)

    def test_one_thread_across_batches_uses_each_original_owner(self):
        proof = self.usage_proof()
        proof["calls"].reverse()
        self.reject_correction(proof)
        proof["calls"].reverse()
        self.corrected(proof)

    def test_committed_overlay_can_be_retried_without_duplicate_correction(self):
        proof = self.usage_proof()
        results = self.concurrent(lambda i: self.model.correct_usage(proof))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.sql("SELECT count(*) FROM ar.usage_correction WHERE account_id=%s"), 1)

    def test_continuation_then_repeated_correction_keeps_current_counter(self):
        proof = self.usage_proof()
        applied = self.corrected(proof)
        self.model.settle(self.reserve("later"), response=ProviderResponse.create(
            {}, thread_id="another", usage={"input_tokens": 8, "output_tokens": 3}))
        self.assertEqual(self.model.correct_usage(proof), applied)
        self.assertEqual(self.totals()["reported_input"], 20)
