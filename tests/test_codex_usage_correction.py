"""Regression contracts for codex usage correction."""

from copy import deepcopy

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

    def test_incomplete_or_altered_corrections_leave_original_proof_reusable(self):
        proof = self.usage_proof()
        calls, events = proof["calls"], proof["native_usage_events"]
        missing_output = deepcopy(events)
        del missing_output[1]["output_tokens"]
        for defect, changes in (
            ("missing call", {"calls": calls[1:]}),
            ("wrong thread", {"thread_id": "unrelated"}),
            ("duplicate", {"calls": [calls[0], calls[0]]}),
            ("order", {"calls": list(reversed(calls))}),
            ("digest", {"calls": [dict(calls[0], record_sha256="0" * 64), calls[1]]}),
            ("missing event", {"native_usage_events": events[:-1]}),
            ("missing output", {"native_usage_events": missing_output}),
            ("wrong input", {"native_usage_events": [events[0], dict(events[1], input_tokens=13)]}),
        ):
            with self.subTest(defect=defect):
                self.reject_correction(deepcopy({**proof, **changes}))
                self.assertEqual(self.sql("SELECT count(*) FROM ar.usage_correction WHERE account_id=%s"), 0)
        self.corrected(proof)

    def test_interrupted_seed_keeps_calls_blocked_until_idempotent_completion(self):
        proof = self.usage_proof()
        ticket = self.reserve("field/3")
        self.reject_correction(proof)
        self.model.settle(ticket, response=ProviderResponse.create({"next": True}))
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
