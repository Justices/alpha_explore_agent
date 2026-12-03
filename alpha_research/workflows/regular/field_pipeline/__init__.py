"""Composition of a field group's durable producer, dispatcher and recovery."""

from dataclasses import dataclass
from alpha_research.workflows.regular.field_pipeline.common import research_slots
from alpha_research.workflows.regular.field_pipeline.groups import (
    ExpressionGroupRepository,
)
from alpha_research.workflows.regular.field_pipeline.producer import ExpressionProducer
from alpha_research.workflows.regular.field_pipeline.dispatcher import (
    SimulationDispatcher,
)
from alpha_research.workflows.regular.field_pipeline.recovery import FieldGroupRecovery


@dataclass(frozen=True)
class FieldExecutionRun:
    producer: ExpressionProducer
    dispatcher: SimulationDispatcher
    recovery: FieldGroupRecovery


class FieldPipelineFactory:
    def __init__(
        self,
        *,
        gateway,
        simulation,
        simulation_cache,
        batches,
        recovery,
        case_evidence,
        stop_flag,
        slots,
    ):
        self.gateway = gateway
        self.simulation = simulation
        self.simulation_cache = simulation_cache
        self.batches = batches
        self.recovery = recovery
        self.case_evidence = case_evidence
        self.stop_flag = stop_flag
        self.slots = research_slots(slots)

    def create(self, batch_dir, context):
        groups = ExpressionGroupRepository(batch_dir, context)
        dispatcher = SimulationDispatcher(
            groups=groups,
            gateway=self.gateway,
            simulation=self.simulation,
            simulation_cache=self.simulation_cache,
            batches=self.batches,
            stop_flag=self.stop_flag,
            slots=self.slots,
        )
        producer = ExpressionProducer(repository=groups, dispatcher=dispatcher)
        recovery = FieldGroupRecovery(
            repository=groups,
            dispatcher=dispatcher,
            recovery=self.recovery,
            gateway=self.gateway,
            case_evidence=self.case_evidence,
        )
        return FieldExecutionRun(producer, dispatcher, recovery)


__all__ = ["FieldPipelineFactory", "FieldExecutionRun", "research_slots"]
