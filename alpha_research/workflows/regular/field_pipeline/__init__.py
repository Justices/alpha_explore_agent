"""Regular research producer and streaming simulation pipeline composition."""
from pathlib import Path
from queue import Queue, Empty, Full
from threading import Event, Thread

from alpha_research.workflows.regular.field_pipeline.common import research_slots
from alpha_research.workflows.regular.field_pipeline.producer import ResearchProducerMixin
from alpha_research.workflows.regular.field_pipeline.queue import ExpressionQueueMixin
from alpha_research.workflows.regular.field_pipeline.consumer import SimulationConsumerMixin


class ResearchProducer(
        ResearchProducerMixin, ExpressionQueueMixin, SimulationConsumerMixin):
    def __init__(self, agent, batch_dir, context):
        self.agent = agent
        self.batch = Path(batch_dir)
        self.context = context
        self.plan_path = self.batch / "field_research_plan.json"
        self.groups = []
        self.jobs = {}
        self.failed = []
        self.slots = research_slots(getattr(agent, "simulation_slots", None))
        self._queue = Queue(maxsize=2 * self.slots)
        self._producer_done = Event()
        self._abort = Event()
        self._consumer = None
        self._consumer_error = None
        self._generation_complete = False
    


StreamingFieldPipeline = ResearchProducer

__all__ = ["ResearchProducer", "StreamingFieldPipeline", "research_slots"]
