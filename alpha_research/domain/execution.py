"""Immutable execution policy and explicit control/evidence ports."""

from dataclasses import dataclass, replace
from typing import Protocol


class ExecutionObserver(Protocol):
    def emit(self, event_type: str, payload: dict) -> None: ...


class ExecutionBinding(Protocol):
    task_id: str

    def bind_research_identity(self, research_id: str) -> None: ...
    def bind_recovery_target(self, kind: str, reference) -> None: ...
    def recovery_target(self) -> dict | None: ...


@dataclass(frozen=True)
class ExecutionPolicy:
    allow_diagnostic_simulations: bool = True
    allow_dataset_optimization: bool = True

    def __post_init__(self):
        if any(
            type(value) is not bool
            for value in (
                self.allow_diagnostic_simulations,
                self.allow_dataset_optimization,
            )
        ):
            raise ValueError("execution permissions must be boolean")

    def restrict(self, *, diagnostics: bool, optimization: bool):
        return ExecutionPolicy(
            self.allow_diagnostic_simulations and diagnostics,
            self.allow_dataset_optimization and optimization,
        )


@dataclass(frozen=True)
class ExecutionContext:
    observer: ExecutionObserver | None = None
    binding: ExecutionBinding | None = None
    policy: ExecutionPolicy = ExecutionPolicy()

    @property
    def controlled(self):
        return self.binding is not None

    @property
    def task_id(self):
        return self.binding.task_id if self.binding is not None else None

    def emit(self, event_type, payload=None):
        if self.observer is not None:
            self.observer.emit(event_type, payload or {})

    def bind_research_identity(self, research_id):
        if self.binding is not None:
            self.binding.bind_research_identity(research_id)

    def bind_recovery_target(self, kind, reference):
        if self.binding is not None:
            self.binding.bind_recovery_target(kind, reference)

    def recovery_target(self):
        return self.binding.recovery_target() if self.binding is not None else None

    def restrict(self, *, diagnostics, optimization):
        return replace(
            self,
            policy=self.policy.restrict(
                diagnostics=diagnostics, optimization=optimization
            ),
        )

    def child_research(self):
        """Keep evidence and restrictions without rebinding the parent's control task."""
        return replace(self, binding=None)
