from alpha_research.agents.decisions import (
    DecisionIdentity,
    DecisionRequest,
    DecisionResult,
)
from alpha_research.agents.model_contracts import ProviderRequest
import json
import sys
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alpha_research.application.model_factory import build_model_provider
from alpha_research.application.model_factory import build_model_invocations
from alpha_research.integrations.model.errors import ModelError


class OfflineOpenAISDK:
    """Offline SDK surface matching OpenAI.chat.completions.create."""

    def __init__(self, content, calls, options, *, usage=None, error=None):
        self.content, self.calls, self.options = content, calls, options
        self.usage, self.error = usage, error
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def create(self, **request):
        self.calls.append((self.options, request))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            model=request["model"],
            usage=SimpleNamespace(
                prompt_tokens=(self.usage or (31, 9))[0],
                completion_tokens=(self.usage or (31, 9))[1],
            ),
            choices=[
                SimpleNamespace(
                    finish_reason="stop", message=SimpleNamespace(content=self.content)
                )
            ],
        )


def offline_sdk(content, calls, *, usage=None, error=None):
    return lambda **opts: OfflineOpenAISDK(
        content, calls, opts, usage=usage, error=error
    )


class TestConfiguredModelClient(unittest.TestCase):
    def test_claude_invalid_decision_preserves_raw_response(self):
        output = {
            "type": "result",
            "subtype": "success",
            "result": "The simulations did not support the hypothesis.",
        }
        client = build_model_provider({"provider": "claude_cli"})
        with (
            patch("shutil.which", return_value=sys.executable),
            patch(
                "subprocess.run",
                return_value=CompletedProcess([], 0, json.dumps(output), ""),
            ) as run,
        ):
            with self.assertRaisesRegex(ModelError, "invalid JSON decision") as failure:
                (
                    _provider_response := client.complete(
                        ProviderRequest.create("attribute_results", {})
                    )
                ).decision
        prompt = json.loads(run.call_args.kwargs["input"])
        self.assertIn("exactly one JSON object", prompt["instruction"])
        self.assertEqual(failure.exception.receipt.response_text, output["result"])

    def test_codex_thread_is_resumed_by_research_id_across_recorders(self):
        thread_ids = iter(
            [
                "11111111-1111-4111-8111-111111111111",
                "22222222-2222-4222-8222-222222222222",
            ]
        )
        commands = []

        def run(command, **kwargs):
            commands.append(command)
            thread_id = command[-2] if "resume" in command else next(thread_ids)
            events = [
                {"type": "thread.started", "thread_id": thread_id},
                {
                    "type": "item.completed",
                    "item": {"type": "agent_message", "text": '{"ok":true}'},
                },
                {"type": "turn.completed", "usage": {"input_tokens": 9, "output_tokens": 0}},
            ]
            return CompletedProcess(command, 0, "\n".join(map(json.dumps, events)), "")

        with (
            tempfile.TemporaryDirectory() as root,
            patch("shutil.which", return_value=sys.executable),
            patch("subprocess.run", side_effect=run),
        ):
            for research_id, task in [
                ("regular:first", "plan_probes"),
                ("regular:second", "plan_probes"),
                ("regular:first", "construct_batch"),
            ]:
                recorder = build_model_invocations(
                    build_model_provider({"provider": "codex_cli"}), Path(root)
                )
                recorder_identity = DecisionIdentity.create(research_id=research_id)
                self.assertEqual(
                    (
                        _decision_result := recorder.invoke(
                            DecisionRequest.create(task, {}, identity=recorder_identity)
                        )
                    ).decision,
                    {"ok": True},
                )
                self.assertRegex(_decision_result.call_id, r"^[0-9a-f]{32}$")
            self.assertNotIn("--ephemeral", commands[0])
            self.assertNotIn("resume", commands[1])
            self.assertEqual(
                commands[2][-2:], ["11111111-1111-4111-8111-111111111111", "-"]
            )
            rows = [
                json.loads(path.read_text(encoding="utf-8"))
                for path in (Path(root) / "logs" / "model_calls").glob("*.record.json")
            ]
            first = [row for row in rows if row["research_id"] == "regular:first"]
            self.assertEqual(
                {row["codex_thread_id"] for row in first},
                {"11111111-1111-4111-8111-111111111111"},
            )

    def test_codex_semantic_ephemeral_does_not_advance_persistent_thread(self):
        commands = []
        persistent_thread = "11111111-1111-4111-8111-111111111111"
        ephemeral_thread = "22222222-2222-4222-8222-222222222222"

        def run(command, **kwargs):
            commands.append(command)
            ephemeral = "--ephemeral" in command
            events = [
                {"type": "thread.started", "thread_id": ephemeral_thread if ephemeral else persistent_thread},
                {"type": "item.completed", "item": {"type": "agent_message", "text": '{"ok":true}'}},
                {"type": "turn.completed", "usage": {
                    "input_tokens": 18 if "resume" in command else 9, "output_tokens": 0}},
            ]
            return CompletedProcess(command, 0, "\\n".join(map(json.dumps, events)), "")

        with (
            tempfile.TemporaryDirectory() as root,
            patch("shutil.which", return_value=sys.executable),
            patch("subprocess.run", side_effect=run),
        ):
            recorder = build_model_invocations(build_model_provider(
                {"provider": "codex_cli", "session": "semantic_ephemeral"}), Path(root))
            identity = DecisionIdentity.create(research_id="regular:hybrid")
            for index, task in enumerate(("analyze_dataset_semantics", "plan_probes",
                                          "analyze_field_semantics", "construct_batch")):
                result = recorder.invoke(DecisionRequest.create(task, {"packet": index}, identity=identity))
                self.assertEqual(result.decision, {"ok": True})
            self.assertEqual(len(commands), 4)
            self.assertIn("--ephemeral", commands[0])
            self.assertIn("--ephemeral", commands[2])
            self.assertNotIn("resume", commands[0])
            self.assertNotIn("resume", commands[2])
            self.assertNotIn("--ephemeral", commands[1])
            self.assertNotIn("resume", commands[1])
            self.assertEqual(commands[3][-2:], [persistent_thread, "-"])
            threads = list((Path(root) / "codex_threads").glob("*/thread.json"))
            self.assertEqual(len(threads), 1)
            self.assertEqual(json.loads(threads[0].read_text(encoding="utf-8"))["thread_id"],
                             persistent_thread)
            records = [json.loads(path.read_text(encoding="utf-8")) for path in
                       (Path(root) / "logs" / "model_calls").glob("*.record.json")]
            self.assertEqual(len(records), 4)
            by_task = {row["task"]: row for row in records}
            for task in ("analyze_dataset_semantics", "analyze_field_semantics"):
                self.assertIsNone(by_task[task].get("codex_thread_id"))
                self.assertEqual(by_task[task]["token_in"], 9)
            for task in ("plan_probes", "construct_batch"):
                self.assertEqual(by_task[task]["codex_thread_id"], persistent_thread)
                self.assertEqual(by_task[task]["token_in"], 9)

    def test_unknown_codex_thread_creation_blocks_a_second_start(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch("shutil.which", return_value=sys.executable),
            patch(
                "subprocess.run", return_value=CompletedProcess([], 1, "", "")
            ) as run,
        ):
            for reason in ("exited with code 1", "thread creation is unresolved"):
                recorder = build_model_invocations(
                    build_model_provider({"provider": "codex_cli"}), Path(root)
                )
                recorder_identity = DecisionIdentity.create(
                    research_id="regular:ambiguous"
                )
                with self.assertRaisesRegex(ModelError, reason):
                    (
                        _decision_result := recorder.invoke(
                            DecisionRequest.create(
                                "plan_probes", {}, identity=recorder_identity
                            )
                        )
                    ).decision
            self.assertEqual(run.call_count, 1)

    def test_role_router_selects_claude_runtime_and_records_identity(self):
        from alpha_research.application.model_factory import build_model_runtime

        output = {
            "type": "result",
            "subtype": "success",
            "result": '{"classification":"fixture"}',
            "usage": {"input_tokens": 7, "output_tokens": 2},
        }
        model = build_model_runtime(
            {
                "provider": "role_router",
                "default_role": "research_lead",
                "task_roles": {
                    "attribute_results": "research_executor",
                    "diagnose_failures": "research_executor",
                },
                "roles": {
                    "research_lead": {"backend": "http"},
                    "research_executor": {"backend": "claude"},
                },
                "backends": {
                    "claude": {"provider": "claude_cli", "session": "ephemeral"},
                    "http": {
                        "provider": "openai_sdk",
                        "base_url": "https://model.example/v1",
                        "model": "research-model",
                        "api_key_env": "TEST_MODEL_KEY",
                    },
                },
            }
        )
        with (
            tempfile.TemporaryDirectory() as root,
            patch("shutil.which", return_value=sys.executable),
            patch(
                "subprocess.run",
                return_value=CompletedProcess([], 0, json.dumps(output), ""),
            ) as run,
        ):
            recorder = build_model_invocations(model, Path(root))
            recorder_identity = DecisionIdentity.create()
            for task in ("attribute_results", "diagnose_failures"):
                self.assertEqual(
                    (
                        _decision_result := recorder.invoke(
                            DecisionRequest.create(task, {}, identity=recorder_identity)
                        )
                    ).decision,
                    {"classification": "fixture"},
                )
            self.assertEqual(run.call_count, 2)
            command = run.call_args.args[0]
            self.assertIn("--no-session-persistence", command)
            self.assertIn("--tools", command)
            prompt = json.loads(run.call_args.kwargs["input"])
            self.assertEqual(prompt["task"], "diagnose_failures")
            rows = [
                json.loads(path.read_text(encoding="utf-8"))
                for path in (Path(root) / "logs" / "model_calls").glob("*.record.json")
            ]
            self.assertEqual({row["provider"] for row in rows}, {"claude_cli"})
            self.assertEqual({row["agent_role"] for row in rows}, {"research_executor"})
            self.assertEqual({row["token_in"] for row in rows}, {7})
            self.assertEqual(
                model.route_for("construct_batch").backend["provider"], "openai_sdk"
            )

    def test_old_router_and_agy_cli_are_not_runtime_entrypoints(self):
        from alpha_research.application.model_factory import build_model_runtime

        with self.assertRaisesRegex(ModelError, "provider=role_router"):
            build_model_runtime({"provider": "router", "backends": {}})
        with self.assertRaisesRegex(ModelError, "provider=role_router"):
            build_model_runtime({"provider": "agy_cli"})

    def test_codex_and_claude_tools_parse_json_and_usage(self):
        fixtures = {
            "codex_cli": "\n".join(
                json.dumps(event)
                for event in [
                    {
                        "type": "item.completed",
                        "item": {"type": "agent_message", "text": '{"ok":true}'},
                    },
                    {"type": "turn.completed", "usage": {"input_tokens": 9}},
                ]
            ),
            "claude_cli": json.dumps(
                {
                    "type": "result",
                    "subtype": "success",
                    "result": '{"ok":true}',
                    "usage": {"input_tokens": 9},
                }
            ),
        }
        for provider, output in fixtures.items():
            with (
                self.subTest(provider=provider),
                patch("shutil.which", return_value=sys.executable),
                patch(
                    "subprocess.run", return_value=CompletedProcess([], 0, output, "")
                ) as run,
            ):
                client = build_model_provider(
                    {"provider": provider},
                    environ={"PATH": "fixture", "BRAIN_CREDENTIALS_FILE": "secret"},
                )
                self.assertEqual(
                    (
                        _provider_response := client.complete(
                            ProviderRequest.create("construct_batch", {})
                        )
                    ).decision,
                    {"ok": True},
                )
                self.assertEqual(_provider_response.receipt.usage, {"input_tokens": 9})
                self.assertNotIn("BRAIN_CREDENTIALS_FILE", run.call_args.kwargs["env"])
                self.assertNotIn("construct_batch", run.call_args.args[0])

    def test_openai_sdk_model_api_uses_base_url_and_no_retries(self):
        requests = []
        client = build_model_provider(
            {
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "research-model",
                "api_key_env": "TEST_MODEL_KEY",
            },
            sdk_factory=offline_sdk('{"dataset_id":"risk60"}', requests),
            environ={"TEST_MODEL_KEY": "secret"},
        )
        self.assertEqual(
            (
                _provider_response := client.complete(
                    ProviderRequest.create("select_dataset", {"region": "GLB"})
                )
            ).decision,
            {"dataset_id": "risk60"},
        )
        opts, request = requests[0]
        self.assertEqual(opts["api_key"], "secret")
        self.assertEqual(opts["base_url"], "https://model.example/v1")
        self.assertEqual(opts["max_retries"], 0)
        self.assertEqual(request["model"], "research-model")
        self.assertEqual(request["response_format"], {"type": "json_object"})
        self.assertIn("select_dataset", request["messages"][0]["content"])
        self.assertNotIn("tools", request)
        self.assertEqual(
            _provider_response.receipt.usage,
            {"prompt_tokens": 31, "completion_tokens": 9},
        )
        self.assertEqual(_provider_response.receipt.model, "research-model")

    def test_openai_sdk_supports_fenced_json_and_none_response_format(self):
        requests = []
        client = build_model_provider(
            {
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "research-model",
                "api_key_env": "TEST_MODEL_KEY",
                "response_format": "none",
            },
            sdk_factory=offline_sdk(
                'Scope selection\n```json\n{"universe":"TOPDIV3000"}\n```\nValidated.',
                requests,
            ),
            environ={"TEST_MODEL_KEY": "secret"},
        )
        self.assertEqual(
            (
                _provider_response := client.complete(
                    ProviderRequest.create("select_scope", {})
                )
            ).decision,
            {"universe": "TOPDIV3000"},
        )
        self.assertNotIn("response_format", requests[0][1])

    def test_openai_sdk_missing_key_fails_without_sdk_creation(self):
        client = build_model_provider(
            {
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "research-model",
                "api_key_env": "TEST_MODEL_KEY",
            },
            sdk_factory=lambda **opts: self.fail("SDK opened without a key"),
            environ={},
        )
        with self.assertRaises(ModelError):
            (
                _provider_response := client.complete(
                    ProviderRequest.create("select_dataset", {})
                )
            ).decision

    def test_openai_sdk_invalid_text_preserved_in_durable_error_evidence(self):
        requests = []
        client = build_model_provider(
            {
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "research-model",
                "api_key_env": "TEST_MODEL_KEY",
            },
            sdk_factory=offline_sdk("```json\\n{broken}\\n```", requests),
            environ={"TEST_MODEL_KEY": "secret"},
        )
        with tempfile.TemporaryDirectory() as root:
            recorder = build_model_invocations(client, Path(root))
            recorder_identity = DecisionIdentity.create()
            with self.assertRaisesRegex(ModelError, "valid JSON"):
                (
                    _decision_result := recorder.invoke(
                        DecisionRequest.create(
                            "select_dataset",
                            {"region": "GLB"},
                            identity=recorder_identity,
                        )
                    )
                ).decision
            files = list((Path(root) / "logs" / "model_calls").glob("*.response.json"))
            self.assertEqual(len(files), 1)
            stored = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertEqual(stored["service_text"], "```json\\n{broken}\\n```")
            self.assertEqual(stored["status"], "error")

    def test_old_raw_http_providers_are_rejected(self):
        for provider in ("openai_compatible", "anthropic_compatible", "json_http"):
            with self.subTest(provider=provider):
                with self.assertRaisesRegex(ModelError, "unsupported model provider"):
                    build_model_provider(
                        {"provider": provider},
                        sdk_factory=lambda **opts: self.fail("legacy route reached"),
                        environ={"TEST_MODEL_KEY": "fixture"},
                    )

    def test_construction_prompt_requests_ex_ante_evidence(self):
        calls = []
        client = build_model_provider(
            {
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "research-model",
                "api_key_env": "TEST_MODEL_KEY",
            },
            sdk_factory=offline_sdk("{}", calls),
            environ={"TEST_MODEL_KEY": "secret"},
        )
        (
            _provider_response := client.complete(
                ProviderRequest.create("construct_batch", {})
            )
        ).decision
        prompt = json.dumps(calls[0][1]["messages"])
        self.assertIn("expected_sign", prompt)
        self.assertIn("failure_criterion", prompt)
        self.assertIn("field constraints", prompt)

    def test_batch_audit_is_incremental_and_rebinding_does_not_recopy(self):
        from alpha_research.application.model_factory import build_model_runtime

        with tempfile.TemporaryDirectory() as root:
            config = json.loads(
                (
                    Path(__file__).resolve().parent.parent / "config.mock.example.json"
                ).read_text(encoding="utf-8")
            )["model"]
            recorder = build_model_invocations(build_model_runtime(config), Path(root))
            recorder_identity = DecisionIdentity.create(research_id="R1")
            batch = Path(root) / "batch"
            recorder_identity = recorder.attach_batch(recorder_identity, batch)
            (
                _decision_result := recorder.invoke(
                    DecisionRequest.create(
                        "plan_experiments",
                        {"round_index": 0},
                        identity=recorder_identity,
                    )
                )
            ).decision
            first_manifest = json.loads(
                (batch / "model_call_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(first_manifest["calls"]), 1)
            self.assertTrue(first_manifest["calls"][0]["response_sha256"])
            with patch(
                "alpha_research.integrations.model.journal.shutil.copy2",
                side_effect=AssertionError("old model audit copied twice"),
            ):
                recorder_identity = recorder.attach_batch(recorder_identity, batch)
            (
                _decision_result := recorder.invoke(
                    DecisionRequest.create(
                        "attribute_results",
                        {"round_index": 0},
                        identity=recorder_identity,
                    )
                )
            ).decision
            manifest = json.loads(
                (batch / "model_call_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(manifest["calls"]), 2)
            events = [
                json.loads(line)
                for line in (Path(root) / "logs" / "model_log.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ]
            self.assertEqual(len(events), 4)
            self.assertEqual({row["status"] for row in events}, {"in_flight", "ok"})
            self.assertEqual(len({row["call_id"] for row in events}), 2)

    def test_corrupted_model_manifest_blocks_reexecution(self):
        from alpha_research.application.model_factory import build_model_runtime

        with tempfile.TemporaryDirectory() as root:
            config = json.loads(
                (
                    Path(__file__).resolve().parent.parent / "config.mock.example.json"
                ).read_text(encoding="utf-8")
            )["model"]
            batch = Path(root) / "batch"
            first = build_model_invocations(build_model_runtime(config), Path(root))
            first_identity = DecisionIdentity.create(research_id="R1")
            first_identity = first.attach_batch(first_identity, batch)
            (
                _decision_result := first.invoke(
                    DecisionRequest.create(
                        "attribute_results", {}, identity=first_identity
                    )
                )
            ).decision
            manifest = batch / "model_call_manifest.json"
            manifest.write_text("{truncated", encoding="utf-8")
            second = build_model_invocations(build_model_runtime(config), Path(root))
            second_identity = DecisionIdentity.create(research_id="R1")
            second_identity = second_identity.for_batch(batch)
            with self.assertRaisesRegex(ModelError, "unreadable; replay blocked"):
                (
                    _decision_result := second.invoke(
                        DecisionRequest.create(
                            "attribute_results", {}, identity=second_identity
                        )
                    )
                ).decision
            self.assertEqual(
                len(list((Path(root) / "logs" / "model_calls").glob("*.record.json"))),
                1,
            )

    def test_missing_previous_model_response_blocks_automatic_retry(self):
        from alpha_research.application.model_factory import build_model_runtime

        with tempfile.TemporaryDirectory() as root:
            config = json.loads(
                (
                    Path(__file__).resolve().parent.parent / "config.mock.example.json"
                ).read_text(encoding="utf-8")
            )["model"]
            batch = Path(root) / "batch"
            first = build_model_invocations(build_model_runtime(config), Path(root))
            first_identity = DecisionIdentity.create(research_id="R1")
            first_identity = first.attach_batch(first_identity, batch)
            (
                _decision_result := first.invoke(
                    DecisionRequest.create(
                        "attribute_results", {}, identity=first_identity
                    )
                )
            ).decision
            manifest = json.loads(
                (batch / "model_call_manifest.json").read_text(encoding="utf-8")
            )["calls"][0]
            Path(manifest["response_ref"]).unlink()
            Path(manifest["global_response_ref"]).unlink()
            second = build_model_invocations(build_model_runtime(config), Path(root))
            second_identity = DecisionIdentity.create(research_id="R1")
            second_identity = second.attach_batch(second_identity, batch)
            with self.assertRaisesRegex(ModelError, "retry blocked"):
                (
                    _decision_result := second.invoke(
                        DecisionRequest.create(
                            "attribute_results", {}, identity=second_identity
                        )
                    )
                ).decision
            self.assertEqual(
                len(list((Path(root) / "logs" / "model_calls").glob("*.record.json"))),
                1,
            )

    def test_sdk_http_error_preserves_status_without_remote_message(self):
        error = RuntimeError("private provider response")
        error.status_code = 401
        calls = []
        client = build_model_provider(
            {
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "remote-model",
                "api_key_env": "RESEARCH_KEY",
            },
            sdk_factory=offline_sdk("{}", calls, error=error),
            environ={"RESEARCH_KEY": "fixture"},
        )
        with self.assertRaisesRegex(ModelError, r"HTTP 401") as caught:
            (
                _provider_response := client.complete(
                    ProviderRequest.create("select_scope", {})
                )
            ).decision
        self.assertNotIn("private provider response", str(caught.exception))
        self.assertEqual(len(calls), 1)

    def test_real_provider_timeout_does_not_implicitly_retry_on_recovery(self):
        with tempfile.TemporaryDirectory() as root:
            batch = Path(root) / "batch"
            calls = []
            provider = build_model_provider(
                {
                    "provider": "openai_sdk",
                    "base_url": "https://model.example/v1",
                    "model": "remote-model",
                    "api_key_env": "RESEARCH_KEY",
                },
                sdk_factory=offline_sdk(
                    "{}", calls, error=TimeoutError("response lost after provider POST")
                ),
                environ={"RESEARCH_KEY": "fixture"},
            )
            before = build_model_invocations(provider, Path(root))
            before_identity = DecisionIdentity.create(research_id="remote:R1")
            before_identity = before.attach_batch(before_identity, batch)
            with self.assertRaisesRegex(ModelError, "SDK model request failed"):
                (
                    _decision_result := before.invoke(
                        DecisionRequest.create(
                            "attribute_results", {"batch": 1}, identity=before_identity
                        )
                    )
                ).decision
            resumed = build_model_invocations(provider, Path(root))
            resumed_identity = DecisionIdentity.create(research_id="remote:R1")
            resumed_identity = resumed.attach_batch(resumed_identity, batch)
            with self.assertRaisesRegex(ModelError, "explicit state reconciliation"):
                (
                    _decision_result := resumed.invoke(
                        DecisionRequest.create(
                            "attribute_results", {"batch": 1}, identity=resumed_identity
                        )
                    )
                ).decision
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0]["max_retries"], 0)


if __name__ == "__main__":
    unittest.main()
