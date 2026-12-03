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
        self.assertIn("class SimulationDispatcher:", dispatcher)


if __name__ == "__main__":
    unittest.main()
