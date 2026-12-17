"""Architecture checks for the Regular producer/queue/consumer pipeline."""
from pathlib import Path
import unittest


class FieldPipelineArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.package = (Path(__file__).resolve().parents[1] /
                        "alpha_research" / "workflows" / "regular" / "field_pipeline")

    def test_pipeline_composes_producer_queue_and_consumer(self):
        source = (self.package / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("class FieldPipelineFactory:", source)
        self.assertIn("class FieldExecutionRun:", source)
        self.assertFalse(self.package.parent.joinpath("field_pipeline.py").exists())

    def test_pipeline_responsibilities_are_separate(self):
        for module in ("producer.py", "groups.py", "dispatcher.py", "recovery.py", "common.py"):
            self.assertTrue((self.package / module).is_file(), module)
        producer = (self.package / "producer.py").read_text(encoding="utf-8")
        repository = (self.package / "groups.py").read_text(encoding="utf-8")
        dispatcher = (self.package / "dispatcher.py").read_text(encoding="utf-8")
        self.assertIn("class ExpressionProducer:", producer)
        self.assertIn("class ExpressionGroupRepository:", repository)
        self.assertIn("class SimulationDispatcher(SimulationQueue):", dispatcher)

    def test_simulation_queue_is_shared_and_has_no_upper_layer_imports(self):
        import ast
        from alpha_research.simulation.queue import SimulationQueue
        from alpha_research.workflows.regular.field_pipeline.dispatcher import SimulationDispatcher
        from alpha_research.workflows.regular.probe_dispatcher import ProbeDispatcher
        for implementation in (ProbeDispatcher, SimulationDispatcher):
            self.assertTrue(issubclass(implementation, SimulationQueue))
            for operation in ("publish", "wait_slot", "collect", "restore_original"):
                self.assertIs(getattr(implementation, operation), getattr(SimulationQueue, operation))
        foundation = self.package.parents[2] / "simulation" / "queue.py"
        for node in ast.walk(ast.parse(foundation.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for name in ([node.module] if isinstance(node, ast.ImportFrom) else [n.name for n in node.names]):
                    self.assertFalse(name.startswith(("alpha_research.workflows", "alpha_research.application",
                                                      "alpha_research.knowledge", "workbench")), name)


if __name__ == "__main__":
    unittest.main()



class PlatformFailureBoundaryTests(unittest.TestCase):
    def test_port_failure_contract_preserves_adapter_error_identity(self):
        from alpha_research.domain import platform_failures as contract
        from alpha_research.integrations.brain import common, gateway, catalog_error_codes
        self.assertIs(common.PlatformError, contract.PlatformError)
        self.assertIs(common.ManualCatalogRequired, contract.ManualCatalogRequired)
        self.assertIs(gateway.GatewayError, contract.GatewayError)
        self.assertIs(common.NETWORK_FAILURE_MESSAGES, contract.NETWORK_FAILURE_MESSAGES)
        self.assertIs(common.SIMULATION_FAILURE_MESSAGES, contract.SIMULATION_FAILURE_MESSAGES)
        self.assertIs(catalog_error_codes.CATALOG_FAILURE_CODES, contract.CATALOG_FAILURE_CODES)
        failure = gateway.GatewayError("pending", code="SIMULATION_OUTCOME_UNKNOWN")
        self.assertEqual(failure.code, "SIMULATION_OUTCOME_UNKNOWN")
