"""Regression contracts for model client."""

import json
import sys
from subprocess import CompletedProcess
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from alpha_research.agents.model_contracts import (
    ModelError,
    ProviderReceipt,
    ProviderRequest,
    ProviderResponse,
)
from alpha_research.application.model_factory import ModelProviderRegistry
from alpha_research.domain.task_execution import TaskStorageError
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
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=self.content))],
        )


def offline_sdk(content, calls, *, usage=None, error=None):
    return lambda **opts: OfflineOpenAISDK(content, calls, opts, usage=usage, error=error)


class TestConfiguredModelClient(ModelCase):
    def test_codex_semantic_call_preserves_the_prior_thread_receipt(self):
        self.route(codex=True)
        first = self.replay()
        second = self.reserve("semantic/2")
        self.model.settle(second, response=ProviderResponse.create({"field": "next"}))
        self.assertIsNone(self.model.read(second)["response"]["thread_id"])
        self.assertEqual(self.model.read(first)["response"]["thread_id"], "thread-1")

    def test_unsettled_codex_call_blocks_a_second_start(self):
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


    def test_rejected_provider_response_retains_usage_and_cannot_be_redelivered(self):
        self.route()
        receipt = ProviderReceipt.capture(response_text="invalid-private-output", usage={"input_tokens": 7},
                                          request_metadata={"reason": "invalid_json"})
        provider = Mock(side_effect=ModelError("invalid decision", receipt=receipt))
        with self.assertRaises(ModelError):
            self.invoke(provider)
        ticket = self.model.lookup(self.grant.research_id, self.position)
        saved = self.model.read(ticket)
        self.assertEqual(saved["response"]["receipt"]["request_metadata"]["reason"], "invalid_json")
        self.assertEqual((saved["ticket"]["status"], saved["response"]["error_code"]), ("ERROR", "INVALID_DECISION"))
        self.assertNotIn("invalid-private-output", json.dumps(saved, default=str))
        self.assertEqual(self.totals()["reported_input"], 7)
        self.assertIsNone(saved["response"]["token_out"])
        with self.assertRaises(TaskStorageError):
            self.invoke(provider, model=self.reopen())
        self.assertEqual(provider.call_count, 1)

    def test_real_provider_timeout_does_not_implicitly_retry_on_recovery(self):
        self.route()
        provider = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            self.invoke(provider)
        with self.assertRaises(TaskStorageError):
            self.invoke(provider, model=self.reopen())
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(self.totals()["unknown"], 1)


class ProviderClientTests(TestCase):
    def test_claude_invalid_decision_preserves_raw_response(self):
        output = {
            "type": "result",
            "subtype": "success",
            "result": "The simulations did not support the hypothesis.",
        }
        client = ModelProviderRegistry().build({"provider": "claude_cli"})
        with (
            patch("shutil.which", return_value=sys.executable),
            patch(
                "subprocess.run",
                return_value=CompletedProcess([], 0, json.dumps(output), ""),
            ) as run,
        ):
            with self.assertRaisesRegex(ModelError, "invalid JSON decision") as failure:
                (
                    _provider_response := client.complete(ProviderRequest.create("attribute_results", {}))
                ).decision
        prompt = json.loads(run.call_args.kwargs["input"])
        self.assertIn("exactly one JSON object", prompt["instruction"])
        self.assertEqual(failure.exception.receipt.response_text, output["result"])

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
                patch("subprocess.run", return_value=CompletedProcess([], 0, output, "")) as run,
            ):
                client = ModelProviderRegistry(environ={"PATH": "fixture", "BRAIN_CREDENTIALS_FILE": "secret"}).build({"provider": provider})
                self.assertEqual(
                    (
                        _provider_response := client.complete(ProviderRequest.create("construct_batch", {}))
                    ).decision,
                    {"ok": True},
                )
                self.assertEqual(_provider_response.receipt.usage, {"input_tokens": 9})
                self.assertNotIn("BRAIN_CREDENTIALS_FILE", run.call_args.kwargs["env"])
                self.assertNotIn("construct_batch", run.call_args.args[0])

    def test_openai_sdk_model_api_uses_base_url_and_no_retries(self):
        requests = []
        client = ModelProviderRegistry(sdk_factory=offline_sdk('{"dataset_id":"risk60"}', requests), environ={"TEST_MODEL_KEY": "secret"}).build({
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "research-model",
                "api_key_env": "TEST_MODEL_KEY",
            })
        self.assertEqual(
            (
                _provider_response := client.complete(
                    ProviderRequest.create("select_scope", {"region": "GLB"})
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
        self.assertIn("select_scope", request["messages"][0]["content"])
        self.assertNotIn("tools", request)
        self.assertNotIn("max_tokens", request)
        self.assertEqual(
            _provider_response.receipt.usage,
            {"prompt_tokens": 31, "completion_tokens": 9},
        )
        self.assertEqual(_provider_response.receipt.model, "research-model")

    def test_openai_sdk_supports_fenced_json_and_none_response_format(self):
        requests = []
        client = ModelProviderRegistry(sdk_factory=offline_sdk(
                'Scope selection\n```json\n{"universe":"TOPDIV3000"}\n```\nValidated.',
                requests,
            ), environ={"TEST_MODEL_KEY": "secret"}).build({
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "research-model",
                "api_key_env": "TEST_MODEL_KEY",
                "response_format": "none",
            })
        self.assertEqual(
            (_provider_response := client.complete(ProviderRequest.create("select_scope", {}))).decision,
            {"universe": "TOPDIV3000"},
        )
        self.assertNotIn("response_format", requests[0][1])

    def test_openai_sdk_missing_key_fails_without_sdk_creation(self):
        client = ModelProviderRegistry(sdk_factory=lambda **opts: self.fail("SDK opened without a key"), environ={}).build({
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "research-model",
                "api_key_env": "TEST_MODEL_KEY",
            })
        with self.assertRaises(ModelError):
            (_provider_response := client.complete(ProviderRequest.create("select_scope", {}))).decision

    def test_old_raw_http_providers_are_rejected(self):
        for provider in ("openai_compatible", "anthropic_compatible", "json_http"):
            with self.subTest(provider=provider):
                with self.assertRaisesRegex(ModelError, "unsupported model provider"):
                    ModelProviderRegistry(sdk_factory=lambda **opts: self.fail("legacy route reached"), environ={"TEST_MODEL_KEY": "fixture"}).build({"provider": provider})

    def test_construction_prompt_requests_ex_ante_evidence(self):
        calls = []
        client = ModelProviderRegistry(sdk_factory=offline_sdk("{}", calls), environ={"TEST_MODEL_KEY": "secret"}).build({
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "research-model",
                "api_key_env": "TEST_MODEL_KEY",
            })
        (_provider_response := client.complete(ProviderRequest.create("construct_batch", {}))).decision
        prompt = json.dumps(calls[0][1]["messages"])
        self.assertIn("expected_sign", prompt)
        self.assertIn("failure_criterion", prompt)
        self.assertIn("field constraints", prompt)

    def test_sdk_http_error_preserves_status_without_remote_message(self):
        error = RuntimeError("private provider response")
        error.status_code = 401
        calls = []
        client = ModelProviderRegistry(sdk_factory=offline_sdk("{}", calls, error=error), environ={"RESEARCH_KEY": "fixture"}).build({
                "provider": "openai_sdk",
                "base_url": "https://model.example/v1",
                "model": "remote-model",
                "api_key_env": "RESEARCH_KEY",
            })
        with self.assertRaisesRegex(ModelError, r"HTTP 401") as caught:
            (_provider_response := client.complete(ProviderRequest.create("select_scope", {}))).decision
        self.assertNotIn("private provider response", str(caught.exception))
        self.assertEqual(len(calls), 1)
