from alpha_research.application.model_probe import offline_probe

"""Regression contracts for model smoke pair."""


from types import SimpleNamespace
from unittest.mock import Mock, patch

from alpha_research.agents.model_contracts import ProviderRequest, ProviderResponse
from alpha_research.application.model_factory import build_model_provider
from alpha_research.application.model_probe import ModelProbeError
from tests.model_case import ModelCase
from tests.test_postgresql_catalog import _cli


class ModelSmokePairTests(ModelCase):
    def test_without_explicit_authorization_neither_role_invokes_provider(self):
        with patch("subprocess.run", side_effect=AssertionError), self.assertRaises(SystemExit) as exc:
            _cli(self.root,"models","smoke","--role","both")
        self.assertEqual(exc.exception.code,2)
        self.assertEqual(self.client.calls,[])

    def test_authorized_smoke_calls_each_role_only_once_and_without_brain(self):
        self.probe_route()
        provider=Mock(return_value=self.response)
        before=list(self.client.calls)
        roles = ["research_lead", "research_executor"]
        state = offline_probe(self.journal, "check", roles, provider)
        self.assertEqual([a["role"] for a in state["attempts"]], roles)
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(before, self.client.calls)

    def test_contract_mismatch_short_circuits_second_role(self):
        self.probe_route()
        provider = Mock(return_value=ProviderResponse.create({"ready":False}))
        with self.assertRaises(ModelProbeError):
            offline_probe(self.journal,"check",["research_lead","research_executor"],provider)
        self.assertEqual(provider.call_count,1)
        self.assertEqual(self.journal.read("check")["status"], "CONTRACT_MISMATCH")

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
        client = build_model_provider(
            config, sdk_factory=factory, environ={"FIXTURE_MODEL_KEY": "secret"}
        )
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

    def test_probe_persists_one_attempt_and_sealed_response_with_fake_transport(self):
        self.probe_route()
        provider = Mock(return_value=self.response)
        roles = ["research_lead"]
        state = offline_probe(self.journal, "check", roles, provider)
        self.assertEqual(offline_probe(self.journal, "check", roles, provider), state)
        provider.assert_called_once()
        self.assertEqual(state["attempts"][0]["response"], self.response.decision)
        from alpha_research.state.sealed import is_sealed_state
        self.assertTrue(is_sealed_state(self.journal.read("check")))

    def test_single_role_requires_explicit_permission_for_real_provider(self):
        with self.assertRaises(SystemExit):
            _cli(self.root, "--lead","glm","--executor","kimi","models","smoke","--role","research_executor")
        self.assertEqual(self.client.calls,[])
