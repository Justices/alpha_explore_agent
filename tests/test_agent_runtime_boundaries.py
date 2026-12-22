"""Regression contracts for agent runtime boundaries."""


import ast
from pathlib import Path
from unittest.mock import patch

from alpha_research.agents.model_contracts import (
    ProviderRequest,
)
from alpha_research.agents.registry import bundled_registry_path, load_registry
from alpha_research.agents.router import RoleRouter
from alpha_research.application.model_factory import build_model_provider
from alpha_research.integrations.model.json import decode_decision
from alpha_research.integrations.model.providers.antigravity import (
    AntigravityAdapterError,
    decode_json_object,
)
from alpha_research.orchestration.evidence.gateway import (
    ModelGatewayPermissionError,
    _digest,
)
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.fingerprint import fingerprint_json as _canonical_sha256
from tests.model_case import ModelCase


def routes():
    return {
        "provider": "role_router",
        "default_role": "research_lead",
        "task_roles": {"sample_task": "research_executor"},
        "roles": {
            "research_lead": {"backend": "offline_backend"},
            "research_executor": {"backend": "offline_backend"},
        },
        "backends": {
            "offline_backend": {
                "provider": "mock",
                "responses": {"sample_task": {"result": "original"}},
            }
        },
    }


class AgentRuntimeBoundaryTests(ModelCase):
    def test_invocation_and_router_do_not_import_concrete_providers(self):
        root = Path(__file__).resolve().parents[1] / "alpha_research" / "agents"
        for name in ("invocation.py", "router.py"):
            tree = ast.parse((root / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                targets = ([node.module or ""] if isinstance(node, ast.ImportFrom)
                           else [alias.name for alias in node.names]
                           if isinstance(node, ast.Import) else [])
                for target in targets:
                    self.assertFalse(target.startswith("alpha_research.integrations.model.providers"),
                                     f"{name}: {target}")

    def test_provider_lifecycle_preserves_role_namespace_and_ephemeral_contract(self):
        self.route(codex=True)
        ticket = self.replay()
        response = self.model.read(ticket)["response"]
        self.assertEqual(response["thread_id"], "thread-1")
        self.assertEqual(self.sql("SELECT role_name FROM ar.model_call WHERE account_id=%s AND call_id=%s", ticket["call_id"]), "research_lead")
        self.assertNotIn("thread_path", response)

    def test_resolved_nested_backend_state_cannot_mutate_router(self):
        router = RoleRouter(routes(), backend_factory=build_model_provider)
        first = router.route_for("sample_task")
        first.backend["responses"]["sample_task"]["result"] = "injected"
        first.backend["responses"]["sample_task"]["extra"] = True
        second = router.route_for("sample_task")
        self.assertEqual(
            second.backend["responses"]["sample_task"], {"result": "original"}
        )
        self.assertEqual(
            (
                _provider_response := router.complete(
                    ProviderRequest.create("sample_task", {})
                )
            ).decision,
            {"result": "original"},
        )

    def test_recorder_uses_one_metadata_resolution_per_decision(self):
        self.route()
        from unittest.mock import patch

        from alpha_research.agents.configuration import RoleRoutingConfig
        resolve = RoleRoutingConfig.resolve
        with patch.object(RoleRoutingConfig, "resolve", autospec=True, side_effect=resolve) as route:
            self.reserve()
            self.assertEqual(route.call_count, 1)

    def test_invalid_followup_request_cannot_mutate_previous_response_receipt(self):
        router = RoleRouter(routes(), backend_factory=build_model_provider)
        (
            _provider_response := router.complete(
                ProviderRequest.create("sample_task", {})
            )
        ).decision
        self.assertEqual(_provider_response.receipt.model, "offline-mock")
        with self.assertRaisesRegex(ValueError, "provider invocation"):
            (
                _provider_response := router.complete(ProviderRequest.create("", {}))
            ).decision
        self.assertEqual(_provider_response.receipt.model, "offline-mock")
        self.assertIsNone(_provider_response.receipt.usage)
        self.assertIsNone(_provider_response.receipt.thread_id)

    def test_registry_admission_never_builds_dummy_router(self):
        with patch(
            "alpha_research.agents.registry.RoleRoutingConfig.parse",
            side_effect=AssertionError("registry must not construct a router"),
        ):
            registry = load_registry(bundled_registry_path())
        self.assertIn("deepseek", registry["entries"])
        self.assertIn("codex", registry["entries"])

    def test_antigravity_reuses_canonical_decoder_and_rejects_bad_payloads(self):
        for raw in (
            '{"alpha":1}',
            'notes ```json\n{"alpha":1}\n```',
        ):
            with self.subTest(raw=raw):
                self.assertEqual(decode_json_object(raw), decode_decision(raw))
        for invalid in (
            None,
            ["not a string"],
            "not json",
            '```json\n{"a":1}\n``` and ```json\n{"b":2}\n```',
            "[1, 2]",
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(AntigravityAdapterError):
                    decode_json_object(invalid)

    def test_recovery_and_readonly_evidence_use_canonical_fingerprint(self):
        document = {
            "beta": [1, "中", {"unit": None, "pass": True}],
            "alpha": {"z": 0, "a": "catalog"},
        }
        baseline = fingerprint_json(document)
        self.assertEqual(_canonical_sha256(document), baseline)
        self.assertEqual(_digest(document), baseline)
        self.assertEqual(_digest(dict(reversed(list(document.items())))), baseline)
        with self.assertRaisesRegex(
            ModelGatewayPermissionError, "unserializable BRAIN evidence"
        ):
            _digest({"nonfinite": float("nan")})
