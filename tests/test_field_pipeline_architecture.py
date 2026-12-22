"""The production and diagnostic pipelines share one durable group owner."""

import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from alpha_research.application.database_execution import DatabaseExecution
from alpha_research.integrations.brain.runtime.database_groups import DatabaseGroups
from alpha_research.state.postgresql.simulations import SimulationStore


class FieldPipelineArchitectureTests(unittest.TestCase):
    def test_pipeline_composes_producer_queue_and_consumer(self):
        for diagnostic in (False, True):
            with self.subTest(diagnostic=diagnostic):
                groups = Mock(spec=DatabaseGroups)
                groups.publish.return_value = {"new_publication": True}
                groups.charge.return_value = {"charged_at": "fixture", "attempt_id": None}
                worker = DatabaseExecution(Mock(), Mock(), groups)
                worker.submit_new(Mock(), {}, group_key="one", settings={}, variants=[{}], diagnostic=diagnostic)
                self.assertEqual([c[0] for c in groups.method_calls], ["publish", "prepare", "charge", "submit"])
                self.assertIs(groups.publish.call_args.kwargs["diagnostic"], diagnostic)

    def test_pipeline_responsibilities_are_separate(self):
        groups = Mock(spec=DatabaseGroups)
        groups.publish.return_value = {"new_publication": False}
        worker = DatabaseExecution(Mock(), Mock(), groups)
        worker.submit_new(SimpleNamespace(research_id="r"), {}, group_key="one", settings={}, variants=[])
        groups.read.assert_called_once_with("r", "one")
        groups.submit.assert_not_called()
        groups.charge.assert_not_called()
        self.assertFalse(hasattr(SimulationStore, "submit"))

    def test_simulation_queue_is_shared_and_has_no_upper_layer_imports(self):
        root = Path(__file__).resolve().parents[1] / "alpha_research"
        for module in ("state/postgresql/simulations.py", "integrations/brain/runtime/database_groups.py"):
            for node in ast.walk(ast.parse((root / module).read_text(encoding="utf-8"))):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [node.module] if isinstance(node, ast.ImportFrom) else [n.name for n in node.names]
                    for name in names:
                        self.assertFalse(name.startswith(("alpha_research.workflows", "alpha_research.application",
                                                          "workbench")), name)
        for operation in ("publish", "prepare", "charge", "submit", "reconcile"):
            self.assertTrue(callable(getattr(DatabaseGroups, operation)))


class PlatformFailureBoundaryTests(unittest.TestCase):
    def test_port_failure_contract_preserves_adapter_error_identity(self):
        from alpha_research.domain import platform_failures as contract
        from alpha_research.integrations.brain import common, catalog_error_codes
        self.assertIs(common.PlatformError, contract.PlatformError)
        self.assertIs(common.ManualCatalogRequired, contract.ManualCatalogRequired)
        self.assertIs(common.NETWORK_FAILURE_MESSAGES, contract.NETWORK_FAILURE_MESSAGES)
        self.assertIs(common.SIMULATION_FAILURE_MESSAGES, contract.SIMULATION_FAILURE_MESSAGES)
        self.assertIs(catalog_error_codes.CATALOG_FAILURE_CODES, contract.CATALOG_FAILURE_CODES)
        failure = common.PlatformNetworkError("SIMULATION_OUTCOME_UNKNOWN")
        self.assertIsInstance(failure, contract.PlatformError)
        self.assertEqual(failure.recovery_code, "SIMULATION_OUTCOME_UNKNOWN")
