"""Offline regression tests for role routing and shared admission primitives.

All providers are synthetic: no SDK, CLI subprocess or BRAIN requests.
"""

from alpha_research.agents.decisions import (
    DecisionIdentity,
    DecisionRequest,
    DecisionResult,
)
from alpha_research.agents.model_contracts import ProviderRequest
from alpha_research.application.model_factory import build_model_provider
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alpha_research.integrations.model.providers.antigravity import (
    AntigravityAdapterError,
    decode_json_object,
)
from alpha_research.agents.configuration import AgentConfigError, RoleRoutingConfig
from alpha_research.agents.registry import bundled_registry_path, load_registry
from alpha_research.agents.router import RoleRouter
from alpha_research.application.model_factory import build_model_invocations
from alpha_research.integrations.model.json import decode_decision
from alpha_research.orchestration.evidence.gateway import ModelGatewayPermissionError
from alpha_research.orchestration.evidence.gateway import _digest
from alpha_research.state.fingerprint import fingerprint_json as _canonical_sha256
from alpha_research.state.fingerprint import fingerprint_json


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


class AgentRuntimeBoundaryTests(unittest.TestCase):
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
        class CountingRoutes:
            def __init__(self, routing):
                self.inner = routing
                self.resolutions = 0

            def resolve(self, task):
                self.resolutions += 1
                return self.inner.resolve(task)

        router = RoleRouter(routes(), backend_factory=build_model_provider)
        wrapper = CountingRoutes(router.routing)
        router.routing = wrapper
        with tempfile.TemporaryDirectory() as directory:
            recorder = build_model_invocations(router, Path(directory))
            recorder_identity = DecisionIdentity.create(research_id="R1")
            result = (
                _decision_result := recorder.invoke(
                    DecisionRequest.create(
                        "sample_task", {"round_index": 0}, identity=recorder_identity
                    )
                )
            ).decision
            self.assertEqual(result, {"result": "original"})
            self.assertEqual(wrapper.resolutions, 2)
            (record_path,) = (Path(directory) / "logs" / "model_calls").glob(
                "*.record.json"
            )
            record = json.loads(record_path.read_text(encoding="utf-8"))
            self.assertEqual(record["agent_role"], "research_executor")
            self.assertEqual(record["agent_backend"], "offline_backend")
            self.assertTrue(record["route_sha256"])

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


if __name__ == "__main__":
    unittest.main()
