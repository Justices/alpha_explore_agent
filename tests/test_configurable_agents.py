"""Regression contracts for configurable agents."""

import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

from alpha_research.domain.task_execution import TaskStorageError
from types import SimpleNamespace

from alpha_research.agents.configuration import AgentConfigError
from alpha_research.agents.decisions import DecisionIdentity
from alpha_research.agents.model_contracts import (
    ProviderRequest,
    ProviderResponse,
)
from alpha_research.agents.router import RoleRouter
from alpha_research.application.model_factory import (
    build_model_provider,
    build_model_runtime,
)
from alpha_research.integrations.model.providers.antigravity import (
    AntigravityAdapterError,
    AntigravityModelProvider,
    decode_json_object,
)
from alpha_research.research_cycle import OfflineResearchCycle, OfflineSimulationGateway
from alpha_research.research_cycle.contracts import ResearchContractError
from tests.model_case import ModelCase

ROOT = Path(__file__).resolve().parent.parent


def config():
    return json.loads((ROOT / "config.mock.example.json").read_text(encoding="utf-8"))["model"]


def gateway():
    fixtures = ROOT / "tests" / "fixtures" / "research_cycle_simulations.json"
    return OfflineSimulationGateway(json.loads(fixtures.read_text(encoding="utf-8")))


def api_role_config():
    """Two different compatible model services, one shared SDK contract."""
    cfg = config()
    cfg["roles"]["research_lead"]["backend"] = "research_lead_api"
    cfg["roles"]["research_executor"]["backend"] = "research_executor_api"
    cfg["backends"] = {
        "research_lead_api": {
            "provider": "openai_sdk",
            "base_url": "https://lead-provider.example.invalid/v1",
            "model": "<YOUR_LEAD_MODEL_ID>",
            "api_key_env": "RESEARCH_LEAD_API_KEY",
            "response_format": "none",
        },
        "research_executor_api": {
            "provider": "openai_sdk",
            "base_url": "https://executor-provider.example.invalid/v1",
            "model": "<YOUR_EXECUTOR_MODEL_ID>",
            "api_key_env": "RESEARCH_EXECUTOR_API_KEY",
            "response_format": "none",
        },
    }
    return cfg


class OfflineSDK:
    def __init__(self, opts, calls):
        self.options = opts
        self.calls = calls
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def create(self, **kwargs):
        self.calls.append((self.options, kwargs))
        lead = "lead-provider" in self.options["base_url"]
        result = '{"plan":true}' if lead else '{"attributed":true}'
        return SimpleNamespace(
            model=kwargs["model"],
            usage=SimpleNamespace(prompt_tokens=6, completion_tokens=2),
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=result))],
        )


class TestConfigurableAgents(ModelCase):
    def test_role_inspection_is_offline_and_credential_safe(self):
        from alpha_research.agents.inspect import inspect_roles

        cfg = config()
        cfg["backends"]["agy_mock"] = {
            "provider": "antigravity_sdk",
            "api_key_env": "GEMINI_API_KEY",
            "timeout_seconds": 90,
        }
        report = inspect_roles(cfg, ["plan_experiments", "prepare_execution"])
        self.assertTrue(report["validated"])
        self.assertFalse(report["provider_invoked"])
        self.assertEqual(report["task_routes"]["prepare_execution"]["role"], "research_executor")
        self.assertEqual(report["roles"]["research_executor"]["api_key_env"], "GEMINI_API_KEY")
        self.assertEqual(report["roles"]["research_lead"]["provider"], "mock")
        self.assertNotIn("responses", json.dumps(report))

    def test_role_inspection_rejects_unsafe_configuration_without_loading_sdk(self):
        from alpha_research.agents.inspect import inspect_roles

        cfg = config()
        cfg["backends"]["agy_mock"] = {
            "provider": "antigravity_sdk",
            "api_key_env": "GEMINI_API_KEY",
            "mcp_servers": ["unapproved"],
        }
        with self.assertRaises(AgentConfigError):
            inspect_roles(cfg, ["attribute_results"])

    def test_roles_can_use_different_model_families_without_code_change(self):
        cfg = api_role_config()
        traces = []
        credentials = {
            "RESEARCH_LEAD_API_KEY": "offline-lead-key",
            "RESEARCH_EXECUTOR_API_KEY": "offline-executor-key",
        }

        def factory(**options):
            return OfflineSDK(options, traces)

        def build(backend):
            return build_model_provider(backend, sdk_factory=factory, environ=credentials)

        router = RoleRouter(cfg, backend_factory=build)
        self.assertEqual(router.route_for("plan_experiments").role, "research_lead")
        self.assertEqual(router.route_for("plan_experiments").backend_name, "research_lead_api")
        self.assertEqual(
            (
                _provider_response := router.complete(ProviderRequest.create("plan_experiments", {"a": 1}))
            ).decision,
            {"plan": True},
        )
        self.assertEqual(router.route_for("attribute_results").role, "research_executor")
        self.assertEqual(
            (
                _provider_response := router.complete(ProviderRequest.create("attribute_results", {"a": 2}))
            ).decision,
            {"attributed": True},
        )
        self.assertEqual(len(traces), 2)
        self.assertEqual(traces[0][0]["api_key"], "offline-lead-key")
        self.assertEqual(traces[1][0]["api_key"], "offline-executor-key")
        self.assertEqual(traces[0][0]["max_retries"], 0)
        self.assertEqual(traces[1][0]["max_retries"], 0)

        # Routing changes need no business-code change or raw HTTP adapter.
        swapped = api_role_config()
        swapped["roles"]["research_lead"]["backend"] = "research_executor_api"
        swapped["roles"]["research_executor"]["backend"] = "research_lead_api"
        reverse = RoleRouter(swapped, backend_factory=build)
        self.assertEqual(
            (
                _provider_response := reverse.complete(ProviderRequest.create("plan_experiments", {}))
            ).decision,
            {"attributed": True},
        )
        self.assertEqual(
            (
                _provider_response := reverse.complete(ProviderRequest.create("attribute_results", {}))
            ).decision,
            {"plan": True},
        )
        self.assertEqual(len(traces), 4)

    def test_sdk_model_configurations_fail_closed(self):
        cfg = api_role_config()
        cfg["backends"]["research_lead_api"]["base_url"] = "http://public-server/"
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)
        cfg["backends"]["research_lead_api"]["base_url"] = "https://example.invalid/v1"
        cfg["backends"]["research_lead_api"]["api_key_env"] = ""
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)
        cfg["backends"]["research_lead_api"]["api_key_env"] = "RESEARCH_LEAD_API_KEY"
        cfg["backends"]["research_lead_api"]["response_format"] = "unsupported"
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)
        cfg["backends"]["research_lead_api"]["response_format"] = "none"
        cfg["backends"]["research_lead_api"]["additional_permissions"] = ["file_write"]
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)

    def test_sdk_timeout_setting_reaches_client(self):
        cfg = {
            "provider": "openai_sdk",
            "base_url": "https://api.example.invalid/v1",
            "model": "test-model",
            "api_key_env": "TEST_API_KEY",
            "timeout_seconds": 19,
        }
        seen = []

        def factory(**options):
            seen.append(options)
            return OfflineSDK(options, [])

        client = build_model_provider(cfg, sdk_factory=factory, environ={"TEST_API_KEY": "fixture"})
        # OfflineSDK returns a canonical plan/attribute JSON object.
        self.assertEqual(
            (
                _provider_response := client.complete(
                    ProviderRequest.create("plan_experiments", {"fixture": 1})
                )
            ).decision,
            {"attributed": True},
        )
        self.assertEqual(seen[0]["timeout"], 19)
        self.assertEqual(seen[0]["max_retries"], 0)

    def test_routes_lead_and_executor_by_role(self):
        m = build_model_runtime(config())
        self.assertEqual(m.route_for("plan_experiments").role, "research_lead")
        self.assertEqual(m.route_for("attribute_results").role, "research_executor")
        self.assertEqual(
            (_provider_response := m.complete(ProviderRequest.create("attribute_results", {}))).decision[
                "summary"
            ],
            "Synthetic experiment only",
        )

    def test_replace_backend_by_config_without_changing_workflow(self):
        cfg = config()
        cfg["backends"]["second_executor"] = {
            "provider": "mock",
            "responses": {"attribute_results": {"summary": "replacement", "findings": []}},
        }
        cfg["roles"]["research_executor"]["backend"] = "second_executor"
        self.assertEqual(
            (
                _provider_response := build_model_runtime(cfg).complete(
                    ProviderRequest.create("attribute_results", {})
                )
            ).decision["summary"],
            "replacement",
        )

    def test_reject_legacy_agy_cli_in_unattended_router(self):
        cfg = config()
        cfg["backends"]["agy_mock"] = {"provider": "agy_cli"}
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)

    def test_reject_unknown_backend(self):
        cfg = config()
        cfg["roles"]["research_executor"]["backend"] = "missing"
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)

    def test_reject_agy_tools_in_local_preflight(self):
        cfg = config()
        cfg["backends"]["agy_mock"] = {
            "provider": "antigravity_sdk",
            "api_key_env": "GEMINI_API_KEY",
            "tools": ["run_simulation"],
        }
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)

    def test_agy_missing_key_stops_before_network(self):
        client = AntigravityModelProvider(
            {"provider": "antigravity_sdk", "api_key_env": "MISSING_TEST_KEY"},
            environ={},
        )
        with self.assertRaises(AntigravityAdapterError):
            (
                _provider_response := client.complete(ProviderRequest.create("attribute_results", {}))
            ).decision

    def test_strict_agy_json_response(self):
        self.assertEqual(decode_json_object('{"ok":true}'), {"ok": True})
        fenced = "Text:\n" + chr(96) * 3 + 'json\n{"a":1}\n' + chr(96) * 3
        self.assertEqual(decode_json_object(fenced), {"a": 1})
        with self.assertRaises(AntigravityAdapterError):
            decode_json_object("not a JSON object")

    def test_recorder_preserves_selected_role(self):
        self.route()
        ticket = self.replay()
        self.assertEqual(ticket["session_id"], self.request.identity.session_id)
        self.assertEqual(self.totals()["calls"], 1)

    def test_cli_config_rejects_silent_privilege_expansion(self):
        cfg = config()
        cfg["backends"]["codex_mock"] = {
            "provider": "codex_cli",
            "sandbox": "workspace-write",
        }
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)
        cfg["backends"]["codex_mock"]["sandbox"] = "read-only"
        cfg["backends"]["codex_mock"]["session"] = "unsupported"
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)
        cfg["backends"]["codex_mock"]["session"] = "ephemeral"
        cfg["backends"]["codex_mock"]["extra_args"] = ["dangerous"]
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)

    def test_unsafe_agy_skills_and_inline_secrets_are_rejected(self):
        cfg = config()
        cfg["backends"]["agy_mock"] = {
            "provider": "antigravity_sdk",
            "api_key_env": "GEMINI_API_KEY",
            "skills_paths": ["/external/skills"],
        }
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)
        cfg = config()
        cfg["backends"]["codex_mock"]["api_key"] = "plaintext-secret"
        with self.assertRaises(AgentConfigError):
            build_model_runtime(cfg)

    def test_codex_ephemeral_session_does_not_create_thread_binding(self):
        self.route(codex=True)
        ticket = self.replay(response=ProviderResponse.create({"selection": ["z"]}))
        self.assertIsNone(self.model.read(ticket)["response"].get("thread_id"))

    def test_codex_research_roles_have_isolated_threads(self):
        self.route()
        original = self.reserve()
        self.assertEqual(original["session_id"], self.request.identity.session_id)
        self.assertNotEqual(
            DecisionIdentity.for_research("other", dataset_id="demo").session_id, original["session_id"]
        )

    def test_batch_replay_is_bound_to_exact_role_and_backend(self):
        self.route()
        saved = self.replay()
        before = self.totals()
        for change in ("role", "backend"):
            with self.subTest(change=change):
                config = deepcopy(self.config)
                model = config["model"]
                if change == "role":
                    model["roles"]["research_executor"] = {"backend": "offline"}
                    model["task_roles"] = {self.request.task: "research_executor"}
                else:
                    model["backends"]["offline_alt"] = {"provider": "mock"}
                    model["roles"]["research_lead"]["backend"] = "offline_alt"
                changed = RoleRouter(model, backend_factory=Mock()).route_for(self.request.task)
                self.assertEqual(changed.role, "research_executor" if change == "role" else "research_lead")
                self.assertEqual(changed.backend_name, "offline_alt" if change == "backend" else "offline")
                provider = Mock(side_effect=AssertionError("replay cannot dispatch"))
                with self.assertRaises(TaskStorageError):
                    self.invoke(provider, model=self.reopen(config))
                provider.assert_not_called()
                self.assertEqual(self.totals(), before)
                self.assertEqual(self.model.lookup(self.grant.research_id, self.position), saved)

    def test_offline_cycle(self):
        gw = gateway()
        report = OfflineResearchCycle(build_model_runtime(config()), gw).run_once(
            research_id="R1", objective="test", region="CHN"
        )
        self.assertEqual(report["decision"]["action"], "INVESTIGATE")
        self.assertEqual(gw.invocations, ["E1"])
        self.assertEqual(report["candidate_qualification"], "NOT_EVALUATED")
        self.assertFalse(report["simulation_submitted"])
        self.assertFalse(report["alpha_submitted"])

    def test_live_gateway_rejected(self):
        class LiveGateway:
            def execute(self, experiment):
                raise AssertionError("must never be called")

        with self.assertRaises(ResearchContractError):
            OfflineResearchCycle(build_model_runtime(config()), LiveGateway())

    def test_cross_region_experiment_fails_closed(self):
        cfg = config()
        cfg["backends"]["codex_mock"]["responses"]["plan_experiments"]["experiments"][0]["region"] = "USA"
        with self.assertRaises(ResearchContractError):
            OfflineResearchCycle(build_model_runtime(cfg), gateway()).run_once(
                research_id="R1", objective="test", region="CHN"
            )

    def test_unknown_evidence_reference_rejected(self):
        cfg = config()
        cfg["backends"]["codex_mock"]["responses"]["research_decide"]["evidence_refs"] = ["live:unknown"]
        with self.assertRaises(ResearchContractError):
            OfflineResearchCycle(build_model_runtime(cfg), gateway()).run_once(
                research_id="R1", objective="test", region="CHN"
            )

    def test_executor_may_not_inject_unapproved_experiments(self):
        cfg = config()
        cfg["backends"]["agy_mock"]["responses"]["prepare_execution"]["experiment_ids"] = [
            "E1",
            "UNAUTHORIZED",
        ]
        gw = gateway()
        with self.assertRaisesRegex(ResearchContractError, "unauthorized"):
            OfflineResearchCycle(build_model_runtime(cfg), gw).run_once(
                research_id="R1", objective="test", region="CHN"
            )
        self.assertEqual(gw.invocations, [])

    def test_missing_fixture_blocks_experiment(self):
        with self.assertRaises(ResearchContractError):
            OfflineResearchCycle(build_model_runtime(config()), OfflineSimulationGateway({})).run_once(
                research_id="R1", objective="test", region="CHN"
            )

    def test_mock_cannot_qualify_candidate(self):
        cfg = config()
        cfg["backends"]["codex_mock"]["responses"]["research_decide"]["action"] = "CANDIDATE"
        report = OfflineResearchCycle(build_model_runtime(cfg), gateway()).run_once(
            research_id="R1", objective="test", region="CHN"
        )
        self.assertEqual(report["decision"]["action"], "CANDIDATE")
        self.assertEqual(report["candidate_qualification"], "NOT_EVALUATED")

    def test_invalid_budget_rejected(self):
        with self.assertRaises(ResearchContractError):
            OfflineResearchCycle(build_model_runtime(config()), gateway(), max_experiments=0)
