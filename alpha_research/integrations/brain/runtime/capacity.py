"""Enforce a task's fixed quota against account-wide unresolved occupancy."""
from alpha_research.domain.simulation_limits import MAX_SLOTS
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.trusted_evidence import read_trusted_json
from alpha_research.observability import get_logger
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.evidence import simulation_path

logger = get_logger(__name__)


def recorded_submission_location(path, marker):
    """Diagnostic classification only; never releases occupancy.

    A matched local receipt does not establish that the remote job is still
    running. Missing/mismatched/unreadable receipts remain unconfirmed.
    """
    try:
        progress = read_trusted_json(path.with_suffix("").with_suffix(".progress.json"), label="slot receipt")
    except (ValueError, OSError, RuntimeError):
        return False
    if not isinstance(progress, dict) or progress.get("status") != "SUBMITTED":
        return False
    for key in ("submission_attempt_id", "request_sha256", "receipt_sha256"):
        value = marker.get(key)
        if not isinstance(value, str) or not value or progress.get(key) != value:
            return False
    try:
        simulation_path(progress.get("resume_url"))
    except (PlatformError, ValueError, TypeError):
        return False
    return True


class TaskSimulationCapacity:
    def __init__(self, *, binding, ledger, identity):
        self.binding = binding
        self.ledger = ledger
        self.identity = identity

    def snapshot(self, *, include_diagnostics=False):
        markers = list(self.ledger.pending(self.identity.namespace()))
        own_root = self.binding.state_root / "platform"
        registered = bool(
            self.binding.task_id
            and LocalFileSystem.path(
                self.binding.shared_state
                / "research_tasks"
                / self.binding.task_id
                / "task.json"
            ).is_file()
        )
        own_markers = [
            (path, marker) for path, marker in markers
            if (self.ledger.owner(path, marker) == self.binding.task_id
                if registered else path.is_relative_to(own_root))
        ]
        own = len(own_markers)
        available = max(0, min(MAX_SLOTS - len(markers), self.binding.slots - own))
        logger.debug("simulation_capacity account_pending=%s task_pending=%s task_reserved=%s available=%s",
                     len(markers), own, self.binding.slots, available)
        result = {"limit": MAX_SLOTS, "pending": len(markers), "available": available}
        if include_diagnostics:
            # Only explicit observation requests do extra local reads. The
            # admission snapshot and ledger authority remain unchanged.
            confirmed = sum(recorded_submission_location(path, marker)
                            for path, marker in own_markers)
            result.update(task_reserved=self.binding.slots, task_pending=own,
                          task_receipt_recorded=confirmed,
                          task_unconfirmed=own - confirmed)
        return result
