"""Offline integration contracts for model routing and durable orchestration.

No provider API, subprocess, or BRAIN gateway is allowed here.
"""

from alpha_research.agents.model_contracts import ProviderRequest
from alpha_research.application.model_factory import ModelProviderRegistry

import unittest

from alpha_research.agents.registry import load_role_profile
from alpha_research.agents.router import RoleRouter


class OfflineModelOrchestrationTests(unittest.TestCase):
    def test_model_tasks_route_to_distinct_mock_roles(self):
        profile = load_role_profile()
        profile["roles"]["research_lead"]["backend"] = "offline-lead"
        profile["roles"]["research_executor"]["backend"] = "offline-executor"
        profile["backends"] = {
            "offline-lead": {
                "kind": "mock",
                "provider": "mock",
                "responses": {"construct_batch": {"source": "lead"}},
            },
            "offline-executor": {
                "kind": "mock",
                "provider": "mock",
                "responses": {"attribute_results": {"source": "executor"}},
            },
        }
        router = RoleRouter(profile, backend_factory=ModelProviderRegistry().build)
        self.assertEqual(router.route_for("construct_batch").role, "research_lead")
        self.assertEqual(router.route_for("attribute_results").role, "research_executor")
        self.assertEqual(
            (_provider_response := router.complete(ProviderRequest.create("construct_batch", {}))).decision[
                "source"
            ],
            "lead",
        )
        self.assertEqual(
            (
                _provider_response := router.complete(ProviderRequest.create("attribute_results", {}))
            ).decision["source"],
            "executor",
        )
        self.assertEqual(len(router.instances), 2)
