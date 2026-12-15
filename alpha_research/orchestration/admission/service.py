"""Reserve a complete task allocation before research construction or launch."""

from alpha_research.state.capacity import can_allocate, effective_capacity
from alpha_research.domain.tasks import AdmittedExecution
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.domain.cognition_tasks import COGNITION_WORKFLOWS, validate_cognition_admission


class AdmissionService:
    def __init__(self, *, runtime, tasks):
        self.runtime = runtime
        self.tasks = tasks

    def inspect(self, row):
        if row["slots"] == 0 or row.get("workflow") in COGNITION_WORKFLOWS:
            validate_cognition_admission(row["workflow"], row["active_args"], row.get("models"), row["slots"])
        allocations = self.runtime.allocation_snapshot()["allocations"]
        platform = self.runtime.capacity_snapshot()
        lock = self.tasks.execution_lock(row["task_id"])
        workspace_available = not SingleWriterLock.is_held(lock) and not any(
            self.tasks.execution_lock(task_id) == lock for task_id in allocations
        )
        return {
            "can_admit": workspace_available
            and can_allocate(row["task_id"], row["slots"], allocations, platform),
            "available": effective_capacity(allocations, platform),
            "allocations": allocations,
            "platform": platform,
        }

    def reserve(self, row):
        if not self.inspect(row)["can_admit"]:
            return None
        task_id = row["task_id"]
        self.runtime.allocator.acquire(
            task_id,
            row["slots"],
            timeout=0,
            stopped=lambda: self.runtime.closing.is_set()
            or self.tasks.stop_path(task_id).exists(),
            **({"cognition": True} if row["slots"] == 0 else {}),
        )
        return AdmittedExecution(
            task_id,
            row["launch_id"],
            self.runtime.runtime_id,
            self.tasks.workspace(task_id),
            self.tasks.root,
            row["slots"],
        )

    def is_allocated(self, task_id):
        return self.runtime.has_task_allocation(task_id)

    def retire(self, task_id):
        self.runtime.retire_task(task_id)
