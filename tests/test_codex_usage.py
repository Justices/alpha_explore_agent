"""Cumulative CLI usage must count each token once across durable resumes."""
import tempfile
import unittest
import json
import sys
from subprocess import CompletedProcess
from unittest.mock import patch
from pathlib import Path

from alpha_research.integrations.model.providers.codex_usage import CodexUsageJournal, codex_thread_path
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
            journal.acknowledge(call_id, usage["codex_usage"])
            self.assertEqual((usage["input_tokens"], usage["output_tokens"]), wanted)
            results.append(usage["input_tokens"] + usage["output_tokens"])
        self.assertEqual(sum(results), 163702)

    def test_legacy_resumed_thread_without_baseline_blocks_before_call(self):
        with self.assertRaisesRegex(CliModelError, "baseline"):
            CodexUsageJournal(self.path).before_call(self.thread, "a" * 32)

    def test_duplicate_call_and_thread_mismatch_block(self):
        journal = CodexUsageJournal(self.path)
        journal.record("a" * 32, self.thread, {}, {"input_tokens": 10, "output_tokens": 2}, require_settlement=False)
        with self.assertRaisesRegex(CliModelError, "already"):
            journal.before_call(self.thread, "a" * 32)
        with self.assertRaisesRegex(CliModelError, "thread"):
            journal.before_call("22222222-2222-4222-8222-222222222222", "b" * 32)

    def test_decreasing_counter_blocks_later_calls(self):
        journal = CodexUsageJournal(self.path)
        journal.record("a" * 32, self.thread, {}, {"input_tokens": 10, "output_tokens": 2}, require_settlement=False)
        baseline = journal.before_call(self.thread, "b" * 32)
        with self.assertRaises(CliModelError):
            journal.record("b" * 32, self.thread, baseline, {"input_tokens": 9, "output_tokens": 3})
        with self.assertRaisesRegex(CliModelError, "reconciliation"):
            CodexUsageJournal(self.path).before_call(self.thread, "c" * 32)

    def test_incomplete_usage_blocks_instead_of_losing_known_baseline(self):
        journal = CodexUsageJournal(self.path)
        journal.record("a" * 32, self.thread, {}, {"input_tokens": 100, "output_tokens": 20}, require_settlement=False)
        baseline = journal.before_call(self.thread, "b" * 32)
        with self.assertRaises(CliModelError):
            journal.record("b" * 32, self.thread, baseline, {"input_tokens": 200})
        with self.assertRaisesRegex(CliModelError, "reconciliation"):
            journal.before_call(self.thread, "c" * 32)

    def test_invalid_decision_still_charges_observed_tokens(self):
        from alpha_research.application.model_factory import build_model_provider, build_model_invocations
        from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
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
                self.path.parent / "state", governance={"max_calls": 10, "max_reported_tokens": 1500,
                    "failover": "manual", "enforce_reported_token_limit": True})
            identity = DecisionIdentity.create(research_id="R1")
            with self.assertRaises(ModelError):
                recorder.invoke(DecisionRequest.create("plan_probes", {"step": 1}, identity=identity))
            self.assertEqual(recorder.budget.status("R1")["reported_tokens"], 1050)
            recorder.invoke(DecisionRequest.create("plan_probes", {"step": 2}, identity=identity))
            self.assertEqual(recorder.budget.status("R1")["reported_tokens"], 2100)
            recorder.invoke(DecisionRequest.create("plan_probes", {"step": 3}, identity=identity))
            self.assertEqual(len(calls), 3)
            self.assertEqual(recorder.budget.status("R1")["reported_tokens"], 3150)
            self.assertFalse(recorder.budget.status("R1")["blocked"])

    def test_receipt_failure_after_usage_write_blocks_another_provider_call(self):
        from alpha_research.application.model_factory import build_model_provider, build_model_invocations
        from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
        from alpha_research.agents.model_contracts import ProviderReceipt
        from alpha_research.integrations.model.errors import ModelError
        events = [
            {"type": "thread.started", "thread_id": self.thread},
            {"type": "item.completed", "item": {"type": "agent_message", "text": '{"ok":true}'}},
            {"type": "turn.completed", "usage": {"input_tokens": 1000, "output_tokens": 50}},
        ]
        result = CompletedProcess([], 0, "\n".join(json.dumps(x) for x in events), "")
        with patch("shutil.which", return_value=sys.executable), patch("subprocess.run", return_value=result) as run:
            recorder = build_model_invocations(build_model_provider({"provider": "codex_cli"}),
                self.path.parent / "state", governance={"max_calls": 10, "max_reported_tokens": 1500, "failover": "manual"})
            identity = DecisionIdentity.create(research_id="R1")
            with patch.object(ProviderReceipt, "capture", side_effect=OSError("receipt interrupted")):
                with self.assertRaises(OSError):
                    recorder.invoke(DecisionRequest.create("plan_probes", {"step": 1}, identity=identity))
            with self.assertRaisesRegex(ModelError, "settlement"):
                recorder.invoke(DecisionRequest.create("plan_probes", {"step": 2}, identity=identity))
            self.assertEqual(run.call_count, 1)

    def test_saved_response_replay_settles_and_confirms_usage_once(self):
        from alpha_research.application.model_factory import build_model_provider, build_model_invocations
        from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
        events = [
            {"type": "thread.started", "thread_id": self.thread},
            {"type": "item.completed", "item": {"type": "agent_message", "text": '{"ok":true}'}},
            {"type": "turn.completed", "usage": {"input_tokens": 1000, "output_tokens": 50}},
        ]
        result = CompletedProcess([], 0, "\n".join(json.dumps(x) for x in events), "")
        for boundary in ("before_budget_settle", "after_budget_settle"):
            with self.subTest(boundary=boundary), patch("shutil.which", return_value=sys.executable), \
                    patch("subprocess.run", return_value=result) as run:
                root = self.path.parent / boundary / "state"
                policy = {"max_calls": 10, "max_reported_tokens": 1500, "failover": "manual"}
                recorder = build_model_invocations(build_model_provider({"provider": "codex_cli"}), root, governance=policy)
                identity = recorder.attach_batch(DecisionIdentity.create(research_id="R1"), root.parent / "batch")
                request = DecisionRequest.create("plan_probes", {"step": 1}, identity=identity)
                interrupted = patch.object(recorder.budget, "settle", side_effect=OSError("interrupted")) \
                    if boundary == "before_budget_settle" else \
                    patch.object(CodexUsageJournal, "acknowledge", side_effect=OSError("interrupted"))
                with interrupted, self.assertRaises(OSError):
                    recorder.invoke(request)
                recorder = build_model_invocations(build_model_provider({"provider": "codex_cli"}), root, governance=policy)
                replay = recorder.invoke(request)
                self.assertTrue(replay.replayed)
                self.assertEqual(recorder.budget.status("R1")["reported_tokens"], 1050)
                self.assertEqual(recorder.budget.status("R1")["attempts"], 1)
                thread_path = codex_thread_path(recorder.state_root, "R1", None)
                before = thread_path.with_name("usage.json").read_bytes()
                recorder.invoke(request)
                self.assertEqual(thread_path.with_name("usage.json").read_bytes(), before)
                self.assertEqual(CodexUsageJournal(thread_path).before_call(self.thread, "f"*32),
                                 {"input_tokens": 1000, "output_tokens": 50})
                self.assertEqual(run.call_count, 1)

    def test_unbound_scope_call_can_be_reconciled_without_provider_retry(self):
        from alpha_research.application.model_factory import build_model_provider, build_model_invocations
        from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
        events = [
            {"type": "thread.started", "thread_id": self.thread},
            {"type": "item.completed", "item": {"type": "agent_message", "text": '{"ok":true}'}},
            {"type": "turn.completed", "usage": {"input_tokens": 1000, "output_tokens": 50}},
        ]
        result = CompletedProcess([], 0, "\n".join(json.dumps(x) for x in events), "")
        for boundary in ("before_budget_settle", "after_budget_settle", "before_terminal_audit"):
            with self.subTest(boundary=boundary), patch("shutil.which", return_value=sys.executable), \
                    patch("subprocess.run", return_value=result) as run:
                root = self.path.parent / boundary / "state"
                policy = {"max_calls": 10, "max_reported_tokens": 1500, "failover": "manual"}
                recorder = build_model_invocations(build_model_provider({"provider": "codex_cli"}), root, governance=policy)
                request = DecisionRequest.create("select_scope", {"region": "EUR"},
                    identity=DecisionIdentity.create(research_id="R1"))
                interrupted = patch.object(recorder.budget, "settle", side_effect=OSError("interrupted")) \
                    if boundary == "before_budget_settle" else \
                    patch.object(CodexUsageJournal, "acknowledge", side_effect=OSError("interrupted"))
                if boundary == "before_terminal_audit":
                    from alpha_research.state.store import atomic_write_json
                    def fail_terminal_audit(path, value):
                        if str(path).endswith(".record.json") and value.get("status") == "ok":
                            raise OSError("interrupted")
                        return atomic_write_json(path, value)
                    interrupted = patch("alpha_research.integrations.model.journal.atomic_write_json",
                                        side_effect=fail_terminal_audit)
                with interrupted, self.assertRaises(OSError):
                    recorder.invoke(request)
                call_id = recorder.budget.read("R1")["calls"][0]["call_id"]
                paths = recorder.journal.call_paths(call_id)
                evidence = {path: path.read_bytes() for path in
                            (paths[:2] if boundary == "before_terminal_audit" else paths)}
                recorder = build_model_invocations(build_model_provider({"provider": "codex_cli"}), root, governance=policy)
                for _ in range(2):
                    report = recorder.reconcile_saved_call("R1", call_id)
                    self.assertEqual(report["budget"]["reported_tokens"], 1050)
                    self.assertEqual(report["budget"]["attempts"], 1)
                self.assertEqual(evidence, {path: path.read_bytes() for path in evidence})
                self.assertEqual(CodexUsageJournal(codex_thread_path(recorder.state_root, "R1", None)).before_call(self.thread, "f"*32),
                                 {"input_tokens": 1000, "output_tokens": 50})
                self.assertEqual(run.call_count, 1)

    def test_unbound_recovery_rejects_usage_that_differs_from_counter_delta(self):
        import hashlib
        from alpha_research.application.model_factory import build_model_provider, build_model_invocations
        from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
        from alpha_research.integrations.model.errors import ModelError
        from alpha_research.state.sealed import seal_state
        from alpha_research.state.fingerprint import canonical_json_bytes
        events = [
            {"type": "thread.started", "thread_id": self.thread},
            {"type": "item.completed", "item": {"type": "agent_message", "text": '{"ok":true}'}},
            {"type": "turn.completed", "usage": {"input_tokens": 1000, "output_tokens": 50}},
        ]
        result = CompletedProcess([], 0, "\n".join(json.dumps(x) for x in events), "")
        with patch("shutil.which", return_value=sys.executable), patch("subprocess.run", return_value=result) as run:
            recorder = build_model_invocations(build_model_provider({"provider": "codex_cli"}),
                self.path.parent / "state", governance={"max_calls": 10, "max_reported_tokens": 1500, "failover": "manual"})
            with patch.object(recorder.budget, "settle", side_effect=OSError("interrupted")), self.assertRaises(OSError):
                recorder.invoke(DecisionRequest.create("select_scope", {"region": "EUR"},
                    identity=DecisionIdentity.create(research_id="R1")))
            call_id = recorder.budget.read("R1")["calls"][0]["call_id"]
            _, response_path, record_path = recorder.journal.call_paths(call_id)
            payload = json.loads(response_path.read_text(encoding="utf-8"))
            payload["token_in"] = 0
            payload = seal_state(payload)
            response_path.write_text(json.dumps(payload), encoding="utf-8")
            record = json.loads(record_path.read_text(encoding="utf-8"))
            record["token_in"] = 0
            record["response_sha256"] = hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
            record_path.write_text(json.dumps(record), encoding="utf-8")
            before = recorder.budget.read("R1")
            with self.assertRaisesRegex(ModelError, "usage"):
                recorder.reconcile_saved_call("R1", call_id)
            self.assertEqual(recorder.budget.read("R1"), before)
            with self.assertRaisesRegex(CliModelError, "settlement"):
                CodexUsageJournal(codex_thread_path(recorder.state_root, "R1", None)).before_call(self.thread, "f"*32)
            self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
