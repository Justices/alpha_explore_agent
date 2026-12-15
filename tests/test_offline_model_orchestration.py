"""Offline integration contracts for model routing and durable orchestration.

No provider API, subprocess, or BRAIN gateway is allowed here.
"""

from alpha_research.agents.model_contracts import ProviderRequest
from alpha_research.application.model_factory import build_model_provider
import tempfile
import unittest

from alpha_research.agents.registry import load_role_profile
from alpha_research.agents.router import RoleRouter
from alpha_research.orchestration.control.service import ControlTaskService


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
        router = RoleRouter(profile, backend_factory=build_model_provider)
        self.assertEqual(router.route_for("construct_batch").role, "research_lead")
        self.assertEqual(
            router.route_for("attribute_results").role, "research_executor"
        )
        self.assertEqual(
            (
                _provider_response := router.complete(
                    ProviderRequest.create("construct_batch", {})
                )
            ).decision["source"],
            "lead",
        )
        self.assertEqual(
            (
                _provider_response := router.complete(
                    ProviderRequest.create("attribute_results", {})
                )
            ).decision["source"],
            "executor",
        )
        self.assertEqual(len(router.instances), 2)

    def test_lead_executor_handoff_with_durable_offline_checkpoints(self):
        profile = load_role_profile()
        profile["roles"]["research_lead"]["backend"] = "offline-lead"
        profile["roles"]["research_executor"]["backend"] = "offline-executor"
        profile["backends"] = {
            "offline-lead": {
                "kind": "mock",
                "provider": "mock",
                "responses": {"construct_batch": {"hypothesis": "synthetic"}},
            },
            "offline-executor": {
                "kind": "mock",
                "provider": "mock",
                "responses": {"attribute_results": {"analysis": "synthetic-only"}},
            },
        }
        router = RoleRouter(profile, backend_factory=build_model_provider)

        class RoleHandoffAdapter:
            def run(self, workflow, step, request, checkpoints, context=None):
                if step == "validate":
                    return {"validated": True}
                if step == "execute":
                    return (
                        _provider_response := router.complete(
                            ProviderRequest.create("construct_batch", request)
                        )
                    ).decision
                if step == "qualify":
                    if checkpoints["execute"]["hypothesis"] != "synthetic":
                        raise AssertionError("missing Lead checkpoint")
                    return (
                        _provider_response := router.complete(
                            ProviderRequest.create(
                                "attribute_results", checkpoints["execute"]
                            )
                        )
                    ).decision
                if step == "collect":
                    return {
                        "lead": checkpoints["execute"],
                        "executor": checkpoints["qualify"],
                    }
                raise AssertionError("unexpected step")

        with tempfile.TemporaryDirectory() as td:
            runner = ControlTaskService(td, adapter=RoleHandoffAdapter())
            task = runner.create("regular", {"objective": "offline role handoff"})
            completed = runner.execute(task["task_id"])
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertEqual(
                completed["result"],
                {
                    "lead": {"hypothesis": "synthetic"},
                    "executor": {"analysis": "synthetic-only"},
                },
            )
            saved = runner.load(task["task_id"])
            self.assertEqual(saved["checkpoints"]["execute"]["hypothesis"], "synthetic")
            self.assertEqual(
                saved["checkpoints"]["qualify"]["analysis"], "synthetic-only"
            )
            self.assertEqual(
                set(router.instances), {"offline-lead", "offline-executor"}
            )


if __name__ == "__main__":
    unittest.main()
