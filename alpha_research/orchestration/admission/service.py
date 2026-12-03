"""Reserve a complete task allocation before research construction or launch."""

from alpha_research.orchestration.tasks.capacity import can_allocate, effective_capacity
from alpha_research.orchestration.tasks.contracts import AdmittedExecution


class AdmissionService:
    def __init__(self, *, runtime, tasks):
        self.runtime = runtime
        self.tasks = tasks

    def inspect(self, row):
        allocations = self.runtime.allocator.snapshot()["allocations"]
        platform = self.runtime.capacity_snapshot()
        return {
            "can_admit": can_allocate(
                row["task_id"], row["slots"], allocations, platform
            ),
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
        )
        return AdmittedExecution(
            task_id,
            row["launch_id"],
            self.runtime.runtime_id,
            self.tasks.workspace(task_id),
            self.tasks.root,
            row["slots"],
        )

    def retire(self, task_id):
        self.runtime.retire_task(task_id)
