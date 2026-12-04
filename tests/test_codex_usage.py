"""Cumulative CLI usage must count each token once across durable resumes."""
import tempfile
import unittest
import json
import sys
from subprocess import CompletedProcess
from unittest.mock import patch
from pathlib import Path

from alpha_research.integrations.model.providers.codex_usage import CodexUsageJournal
from alpha_research.integrations.model.providers.executable import CliModelError


class CodexUsageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "thread.json"
        self.thread = "11111111-1111-4111-8111-111111111111"

    def test_real_cumulative_sequence_counts_once_after_restart(self):
        cumulative = [(25672, 372), (56221, 794), (98689, 4306), (156200, 7502)]
        expected = [(25672, 372), (30549, 422), (42468, 3512), (57511, 3196)]
        results = []
        for i, ((token_in, token_out), wanted) in enumerate(zip(cumulative, expected)):
            journal = CodexUsageJournal(self.path)
            call_id = f"{i + 1:032x}"
            with journal.lease():
                baseline = journal.before_call(self.thread if i else None, call_id)
                usage = journal.record(call_id, self.thread, baseline, {
                    "input_tokens": token_in, "output_tokens": token_out})
            self.assertEqual((usage["input_tokens"], usage["output_tokens"]), wanted)
            results.append(sum(usage.values()))
        self.assertEqual(sum(results), 163702)

    def test_legacy_resumed_thread_without_baseline_blocks_before_call(self):
        with self.assertRaisesRegex(CliModelError, "baseline"):
            CodexUsageJournal(self.path).before_call(self.thread, "a" * 32)

    def test_duplicate_call_and_thread_mismatch_block(self):
        journal = CodexUsageJournal(self.path)
        journal.record("a" * 32, self.thread, {}, {"input_tokens": 10, "output_tokens": 2})
        with self.assertRaisesRegex(CliModelError, "already"):
            journal.before_call(self.thread, "a" * 32)
        with self.assertRaisesRegex(CliModelError, "thread"):
            journal.before_call("22222222-2222-4222-8222-222222222222", "b" * 32)

    def test_decreasing_counter_blocks_later_calls(self):
        journal = CodexUsageJournal(self.path)
        journal.record("a" * 32, self.thread, {}, {"input_tokens": 10, "output_tokens": 2})
        baseline = journal.before_call(self.thread, "b" * 32)
        with self.assertRaises(CliModelError):
            journal.record("b" * 32, self.thread, baseline, {"input_tokens": 9, "output_tokens": 3})
        with self.assertRaisesRegex(CliModelError, "reconciliation"):
            CodexUsageJournal(self.path).before_call(self.thread, "c" * 32)

    def test_incomplete_usage_blocks_instead_of_losing_known_baseline(self):
        journal = CodexUsageJournal(self.path)
        journal.record("a" * 32, self.thread, {}, {"input_tokens": 100, "output_tokens": 20})
        baseline = journal.before_call(self.thread, "b" * 32)
        with self.assertRaises(CliModelError):
            journal.record("b" * 32, self.thread, baseline, {"input_tokens": 200})
        with self.assertRaisesRegex(CliModelError, "reconciliation"):
            journal.before_call(self.thread, "c" * 32)

    def test_invalid_decision_still_charges_observed_tokens(self):
        from alpha_research.application.model_factory import build_model_provider, build_model_invocations
        from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
        from alpha_research.agents.governance import ModelBudgetError
        from alpha_research.integrations.model.errors import ModelError
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            n = len(calls)
            events = [
                {"type": "thread.started", "thread_id": self.thread},
                {"type": "item.completed", "item": {"type": "agent_message",
                    "text": '{"value":NaN}' if n == 1 else '{"ok":true}'}},
                {"type": "turn.completed", "usage": {"input_tokens": 1000*n, "output_tokens": 50*n}},
            ]
            return CompletedProcess(command, 0, "\n".join(json.dumps(x) for x in events), "")
        with patch("shutil.which", return_value=sys.executable), patch("subprocess.run", side_effect=run):
            recorder = build_model_invocations(build_model_provider({"provider": "codex_cli"}),
                self.path.parent / "state", governance={"max_calls": 10, "max_reported_tokens": 1500, "failover": "manual"})
            identity = DecisionIdentity.create(research_id="R1")
            with self.assertRaises(ModelError):
                recorder.invoke(DecisionRequest.create("plan_probes", {"step": 1}, identity=identity))
            self.assertEqual(recorder.budget.status("R1")["reported_tokens"], 1050)
            recorder.invoke(DecisionRequest.create("plan_probes", {"step": 2}, identity=identity))
            self.assertEqual(recorder.budget.status("R1")["reported_tokens"], 2100)
            with self.assertRaises(ModelBudgetError):
                recorder.invoke(DecisionRequest.create("plan_probes", {"step": 3}, identity=identity))
            self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
