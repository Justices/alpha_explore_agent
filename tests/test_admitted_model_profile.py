"""A known additive task route may not invalidate an otherwise identical admission."""
import copy
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import Mock, patch

from alpha_research.agents.registry import (
    bundled_registry_path, load_registry, load_role_profile, select_registered_backends,
)
from alpha_research.application.composition import ResearchCompositionRoot, AdmittedModelProfileChanged
from alpha_research.state.fingerprint import fingerprint_json


class AdmittedModelProfileTests(unittest.TestCase):
    def setUp(self):
        self.assignments = {
            "research_lead": "claude-code",
            "research_executor": "deepseek",
        }
        self.current = select_registered_backends(
            load_role_profile(), load_registry(bundled_registry_path()),
            assignments=self.assignments,
        )
        self.previous = copy.deepcopy(self.current)
        del self.previous["task_roles"]["review_native_signal"]
        self.admitted = fingerprint_json(self.previous)

    def test_composition_accepts_exact_profile_and_rejects_drift_before_clients(self):
        for digest, should_open in ((fingerprint_json(self.current), True), (self.admitted, False), ("0" * 64, False)):
            with self.subTest(should_open=should_open):
                dependencies = Mock()
                root = ResearchCompositionRoot(dependencies)
                resources = SimpleNamespace(
                    root=Path("."), identity=None, stop_signals=None, drain=Mock(),
                    binding=None, admitted={"models": {
                        "lead": "claude-code", "executor": "deepseek", "profile_sha256": digest,
                    }},
                )
                args = SimpleNamespace(command="run-campaign", config=None)
                with (
                    patch("alpha_research.application.composition.load_config", return_value={}),
                    patch("alpha_research.application.composition.ResearchRequestResolver") as resolver,
                    patch("alpha_research.application.composition.prepare_registered_model_runtime",
                          return_value={"model": copy.deepcopy(self.current)}),
                    patch("alpha_research.application.composition.ResearchAgentFactory"),
                ):
                    resolver.return_value.resolve.return_value = SimpleNamespace(needs_model=True)
                    if should_open:
                        root._assemble(resources, args, bundled_registry_path(), self.assignments, {})
                        dependencies.model_client_factory.assert_called_once_with(self.current)
                        dependencies.gateway_factory.assert_called_once()
                    else:
                        with self.assertRaisesRegex(AdmittedModelProfileChanged, "profile changed"):
                            root._assemble(resources, args, bundled_registry_path(), self.assignments, {})
                        dependencies.model_client_factory.assert_not_called()
                        dependencies.gateway_factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
