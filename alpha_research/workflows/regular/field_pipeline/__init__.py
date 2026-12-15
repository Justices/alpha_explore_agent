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
        qualification_reader=None,
    ):
        self.gateway = gateway
        self.simulation = simulation
        self.simulation_cache = simulation_cache
        self.batches = batches
        self.recovery = recovery
        self.case_evidence = case_evidence
        self.stop_flag = stop_flag
        self.slots = research_slots(slots)
        self.qualification_reader = qualification_reader

    def create(self, batch_dir, context, *, execution_context=None):
        groups = ExpressionGroupRepository(batch_dir, context)
        dispatcher = SimulationDispatcher(
            groups=groups,
            gateway=self.gateway,
            simulation=self.simulation,
            simulation_cache=self.simulation_cache,
            batches=self.batches,
            stop_flag=self.stop_flag,
            slots=self.slots,
            deferred=(
                (execution_context is None
                or not execution_context.controlled)and getattr(self.gateway, "supports_deferred_simulations", False)
                is True
            ),
            execution_context=execution_context,
            # Signal research has fewer, higher-value families. Start as soon
            # as the first durable, approved family group exists.
            prefill_groups=1 if context.field_research_version == 3 else 2 * self.slots,
            qualification_reader=(self.qualification_reader
                                  if context.field_research_version == 3 else None),
        )
        producer = ExpressionProducer(repository=groups, dispatcher=dispatcher)
        recovery = FieldGroupRecovery(
            repository=groups,
            dispatcher=dispatcher,
            recovery=self.recovery,
            case_evidence=self.case_evidence,
            batches=self.batches,
        )
        return FieldExecutionRun(producer, dispatcher, recovery)


__all__ = ["FieldPipelineFactory", "FieldExecutionRun", "research_slots"]
