"""Regression contracts for model client."""


import json
import sys
from subprocess import CompletedProcess
from types import SimpleNamespace
from unittest.mock import Mock, patch

from alpha_research.agents.model_contracts import (
    ProviderReceipt,
    ProviderRequest,
    ProviderResponse,
)
from alpha_research.application.model_factory import build_model_provider
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.model.errors import ModelError
from tests.model_case import ModelCase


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


class TestConfiguredModelClient(ModelCase):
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
        self.route(codex=True)
        ticket = self.replay()
        self.assertEqual(self.reopen().read(ticket)["response"]["thread_id"], "thread-1")
        self.assertEqual(ticket["session_id"], self.request.identity.session_id)

    def test_codex_semantic_ephemeral_does_not_advance_persistent_thread(self):
        self.route(codex=True)
        first = self.replay()
        second = self.reserve("semantic/2")
        self.model.settle(second, response=ProviderResponse.create({"field":"next"}))
        self.assertIsNone(self.model.read(second)["response"]["thread_id"])
        self.assertEqual(self.model.read(first)["response"]["thread_id"], "thread-1")

    def test_unknown_codex_thread_creation_blocks_a_second_start(self):
        self.route(codex=True)
        self.interrupted(confirm=True)

    def test_role_router_selects_claude_runtime_and_records_identity(self):
        self.route()
        from copy import deepcopy

        from alpha_research.agents.configuration import RoleRoutingConfig
        config = deepcopy(self.config["model"])
        config["backends"]["offline"] = {"provider": "claude_cli"}
        binding = RoleRoutingConfig.parse(config).resolve(self.request.task)
        self.assertEqual((binding.role, binding.backend["provider"]), ("research_lead", "claude_cli"))
        with self.assertRaises(TaskStorageError):
            self.reserve(model=self.reopen({"model": config}))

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
        self.route()
        ticket = self.reserve()
        receipt = ProviderReceipt.capture(response_text="invalid", request_metadata={"reason":"invalid_json"})
        self.model.settle(ticket, error_code="INVALID_JSON", error_receipt=receipt)
        saved = self.model.read(ticket)
        self.assertEqual(saved["response"]["receipt"]["request_metadata"]["reason"], "invalid_json")
        self.assertEqual(saved["ticket"]["status"], "ERROR")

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
        self.route()
        self.replay()
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='model_audit'"), 1)

    def test_corrupted_model_manifest_blocks_reexecution(self):
        self.route()
        self.forged("session_id", "bad-manifest")

    def test_missing_previous_model_response_blocks_automatic_retry(self):
        self.route()
        self.assertIsNone(self.model.read(self.interrupted())["response"])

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
        self.route()
        provider = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            self.invoke(provider)
        with self.assertRaises(TaskStorageError):
            self.invoke(provider, model=self.reopen())
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(self.totals()["unknown"], 1)
