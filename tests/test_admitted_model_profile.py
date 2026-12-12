"""A known additive task route may not invalidate an otherwise identical admission."""
import copy
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import Mock, patch

from alpha_research.agents.registry import (
    bundled_registry_path, load_registry, load_role_profile, select_registered_backends,
)
from alpha_research.application.model_setup import admitted_profile_compatibility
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

    def test_exact_and_known_additive_route(self):
        saved = copy.deepcopy(self.current)
        self.assertEqual(admitted_profile_compatibility(
            self.current, fingerprint_json(self.current)), "EXACT")
        self.assertEqual(admitted_profile_compatibility(
            self.current, self.admitted), "ADD_NATIVE_SIGNAL_REVIEW")
        self.assertEqual(self.current, saved)
        self.assertEqual(self.current["task_roles"]["review_native_signal"], "research_executor")
        self.assertEqual({k: self.current["task_roles"][k] for k in self.previous["task_roles"]},
                         self.previous["task_roles"])

    def test_any_other_profile_drift_stays_blocked(self):
        for mutation in (
            lambda x: x["backends"]["registry:claude-code"].update(timeout_seconds=999),
            lambda x: x["task_roles"].update(analyze_field_semantics="research_executor"),
            lambda x: x["task_roles"].update(review_native_signal="research_lead"),
            lambda x: x["task_roles"].update(another_task="research_executor"),
            lambda x: x.update(default_role="research_executor"),
            lambda x: x["roles"]["research_lead"].update(backend="registry:deepseek"),
        ):
            with self.subTest(mutation=mutation):
                changed = copy.deepcopy(self.current)
                mutation(changed)
                self.assertIsNone(admitted_profile_compatibility(changed, self.admitted))

    def test_composition_accepts_known_upgrade_and_rejects_unknown_before_clients(self):
        for digest, should_open in ((self.admitted, True), ("0" * 64, False)):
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
