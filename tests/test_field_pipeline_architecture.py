"""Architecture checks for the Regular producer/queue/consumer pipeline."""
from pathlib import Path
import unittest


class FieldPipelineArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.package = (Path(__file__).resolve().parents[1] /
                        "alpha_research" / "workflows" / "regular" / "field_pipeline")

    def test_pipeline_composes_producer_queue_and_consumer(self):
        source = (self.package / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("class ResearchProducer(", source)
        self.assertIn("StreamingFieldPipeline = ResearchProducer", source)
        self.assertFalse(self.package.parent.joinpath("field_pipeline.py").exists())

    def test_pipeline_responsibilities_are_separate(self):
        for module in ("producer.py", "queue.py", "consumer.py", "common.py"):
            self.assertTrue((self.package / module).is_file(), module)
        producer = (self.package / "producer.py").read_text(encoding="utf-8")
        queue = (self.package / "queue.py").read_text(encoding="utf-8")
        consumer = (self.package / "consumer.py").read_text(encoding="utf-8")
        self.assertIn("class ResearchProducerMixin", producer)
        self.assertIn("class ExpressionQueueMixin", queue)
        self.assertIn("class SimulationConsumerMixin", consumer)


if __name__ == "__main__":
    unittest.main()
