"""Unified fail-closed recovery coordinator assembled from domain capabilities."""

from pathlib import Path

from alpha_research.orchestration.recovery.contracts import (
    RecoveryError,
    _now,
    _sha256_bytes,
)
from alpha_research.orchestration.recovery.inspection import RecoveryInspectionMixin
from alpha_research.orchestration.recovery.workflow import RecoveryExecutionMixin
from alpha_research.orchestration.recovery.task import RecoveryTaskMixin


class RecoveryCoordinator(
    RecoveryInspectionMixin, RecoveryExecutionMixin, RecoveryTaskMixin
):
    """Single-writer coordinator for existing workflow-specific recovery paths."""

    REGULAR_SUBMITTING = {
        "POSTING",
        "OUTCOME_UNKNOWN",
        "RESPONSE_RECEIVED",
        "READ_BACK",
    }
    SIMULATION_RECOVERABLE = {
        "POSTING",
        "OUTCOME_UNKNOWN",
        "RESPONSE_RECEIVED",
        "READ_BACK",
    }

    def __init__(self, state_root, *, simulation_recover=None):
        self.state_root = Path(state_root).resolve()
        self.journal_root = (
            self.state_root / "state" / "research_v1_1" / "recoveries"
        )
        self._simulation_recover = simulation_recover
