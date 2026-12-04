"""Legacy cumulative usage correction preserves original response/replay evidence."""
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.governance import ModelBudgetError
from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.model_factory import build_model_invocations
from alpha_research.application.model_usage_correction import ModelUsageCorrectionService
from alpha_research.integrations.model.providers.codex_usage import CodexUsageJournal


class LegacyCodexModel:
    config = {"provider": "codex_cli"}
    totals = [(25672, 372), (56221, 794), (98689, 4306), (156200, 7502)]
    thread_id = "11111111-1111-4111-8111-111111111111"

    def __init__(self):
        self.calls = 0

    def complete(self, request):
        self.thread_path = request.thread_path
        self.thread_path.parent.mkdir(parents=True, exist_ok=True)
        self.thread_path.write_text(json.dumps({"status": "bound", "thread_id": self.thread_id}), encoding="utf-8")
        token_in, token_out = self.totals[self.calls]
        self.calls += 1
        return ProviderResponse.create({"step": request.context["step"]},
            usage={"input_tokens": token_in, "output_tokens": token_out}, thread_id=self.thread_id)


class UsageCorrectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "state"
        self.policy = {"max_calls": 80, "max_reported_tokens": 250000, "failover": "manual"}
        self.model = LegacyCodexModel()
        self.recorder = build_model_invocations(self.model, self.root, governance=self.policy)
        self.batch = self.root.parent / "batch"
        self.identity = self.recorder.attach_batch(DecisionIdentity.create(research_id="R1"), self.batch)
        for i in range(4):
            self.recorder.invoke(DecisionRequest.create("plan_probes", {"step": i}, identity=self.identity))
        self.rollout = self.root.parent / "rollout.jsonl"
        lines = [{"type": "session_meta", "payload": {"id": self.model.thread_id}}]
        lines += [{"type": "event_msg", "payload": {"type": "token_count", "info": {
            "total_token_usage": {"input_tokens": i, "output_tokens": o}}}}
                  for i, o in self.model.totals]
        self.rollout.write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
        self.service = ModelUsageCorrectionService(self.root, self.policy)

    def reconcile(self):
        return self.service.reconcile("R1", thread_id=self.model.thread_id,
            batch_dir=self.batch, rollout_path=self.rollout)

    def test_verified_correction_is_idempotent_and_old_response_still_replays(self):
        before = {p: p.read_bytes() for p in self.root.rglob("*.json")
                  if "model_calls" in p.parts or p.name == "thread.json"}
        original_calls = self.recorder.budget.read("R1")["calls"]
        self.assertEqual(self.recorder.budget.status("R1")["reported_tokens"], 349756)
        report = self.reconcile()
        self.assertEqual(report["after"]["reported_tokens"], 163702)
        self.assertFalse(report["after"]["blocked"])
        self.assertEqual(original_calls, self.recorder.budget.read("R1")["calls"])
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assertEqual(self.reconcile()["after"]["reported_tokens"], 163702)
        self.assertEqual(len(self.recorder.budget.read("R1")["usage_corrections"]), 1)
        result = self.recorder.invoke(DecisionRequest.create("plan_probes", {"step": 0}, identity=self.identity))
        self.assertEqual(result.decision, {"step": 0})
        self.assertEqual(self.model.calls, 4)
        self.assertEqual(CodexUsageJournal(self.model.thread_path).before_call(self.model.thread_id, "f" * 32),
                         {"input_tokens": 156200, "output_tokens": 7502})

    def test_true_limit_still_blocks_after_correction(self):
        self.reconcile()
        self.recorder.budget.reserve("R1", "e" * 32, task="fixture")
        self.recorder.budget.settle("R1", "e" * 32, success=True, token_in=86298, token_out=0)
        self.assertEqual(self.recorder.budget.status("R1")["reported_tokens"], 250000)
        with self.assertRaisesRegex(ModelBudgetError, "token budget exhausted"):
            self.recorder.budget.reserve("R1", "f" * 32, task="fixture")

    def test_unmatched_native_usage_does_not_change_ledger_or_seed_thread(self):
        path, _ = self.recorder.budget._paths("R1")
        before = path.read_bytes()
        self.rollout.write_text(self.rollout.read_text(encoding="utf-8").replace('156200', '156201'), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.reconcile()
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.model.thread_path.with_name("usage.json").exists())

    def test_interrupted_seed_keeps_calls_blocked_until_idempotent_completion(self):
        with patch.object(self.service, "_seed", side_effect=OSError("fixture interruption")):
            with self.assertRaises(OSError):
                self.reconcile()
        self.assertTrue(self.recorder.budget.status("R1")["usage_correction_pending"])
        with self.assertRaisesRegex(ModelBudgetError, "correction pending"):
            self.recorder.budget.reserve("R1", "f" * 32, task="fixture")
        self.assertEqual(self.reconcile()["after"]["reported_tokens"], 163702)
        self.assertEqual(self.model.calls, 4)

    def test_interrupted_overlay_does_not_allow_counter_to_skip_usage(self):
        with patch.object(self.service.budget, "apply_usage_correction", side_effect=OSError("fixture interruption")):
            with self.assertRaises(OSError):
                self.reconcile()
        self.assertTrue(self.model.thread_path.with_name("usage.json").exists())
        with self.assertRaisesRegex(ModelBudgetError, "correction pending"):
            self.recorder.budget.reserve("R1", "f" * 32, task="fixture")
        after = self.reconcile()["after"]
        self.assertEqual(after["reported_tokens"], 163702)
        self.assertFalse(after["usage_correction_pending"])


if __name__ == "__main__":
    unittest.main()
