"""Regression contracts for model smoke pair."""

from types import SimpleNamespace

from alpha_research.agents.model_contracts import ProviderRequest
from alpha_research.application.model_factory import ModelProviderRegistry
from tests.model_case import ModelCase


class ModelSmokePairTests(ModelCase):
    def test_missing_executor_key_rejects_before_any_paid_call(self):
        from alpha_research.agents.doctor import check_registered_roles
        from alpha_research.agents.registry import (
            bundled_registry_path,
            load_registry,
            load_role_profile,
            select_registered_backends,
        )
        effective=select_registered_backends(load_role_profile(),load_registry(bundled_registry_path()),assignments={"research_lead":"glm","research_executor":"kimi"})
        report=check_registered_roles(effective,environ={},sdk_present=lambda:True)
        self.assertFalse(report["roles"]["research_executor"]["ready_local"])
        self.assertFalse(report["provider_invoked"])

    def test_model_probe_caps_output_tokens_without_affecting_research_tasks(self):
        envelopes = []
        options = []

        class OfflineSDK:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def __init__(self):
                self.chat = SimpleNamespace(
                    completions=SimpleNamespace(create=self.create)
                )

            def create(self, **payload):
                envelopes.append(payload)
                return SimpleNamespace(
                    model=payload["model"],
                    usage=SimpleNamespace(prompt_tokens=20, completion_tokens=11),
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(
                                content='{"ready":true,"contract":"model_probe_v1"}'
                            ),
                        )
                    ],
                )

        def factory(**kwargs):
            options.append(kwargs)
            return OfflineSDK()

        config = {
            "provider": "openai_sdk",
            "base_url": "https://example.invalid",
            "api_key_env": "FIXTURE_MODEL_KEY",
            "model": "fixture",
            "response_format": "none",
        }
        client = ModelProviderRegistry(sdk_factory=factory, environ={"FIXTURE_MODEL_KEY": "secret"}).build(config)
        response = (
            _provider_response := client.complete(
                ProviderRequest.create("model_probe", {"no_tools": True})
            )
        ).decision
        self.assertEqual(response, {"ready": True, "contract": "model_probe_v1"})
        self.assertEqual(envelopes[0]["max_tokens"], 512)
        self.assertNotIn("tools", envelopes[0])
        self.assertEqual(options[0]["max_retries"], 0)
        (
            _provider_response := client.complete(
                ProviderRequest.create("attribute_results", {})
            )
        ).decision
        self.assertNotIn("max_tokens", envelopes[1])
