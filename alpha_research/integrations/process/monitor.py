"""Observe an attached CLI's sealed exit without taking over task state."""

from threading import Event
from time import monotonic
import json

from alpha_research.orchestration.tasks.contracts import ProcessEvidence
from alpha_research.state.launch_lifecycle import lifecycle_paths, read_receipt
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError


class AttachedExecutionMonitor:
    def wait(self, spec):
        binding = spec.binding
        _, receipt, lease = lifecycle_paths(
            binding.workspace / "state" / "logs" / "workbench", binding.launch_id
        )
        deadline = monotonic() + 60
        while True:
            row = read_receipt(receipt, binding.launch_id)
            if row and row["status"] == "exited":
                return ProcessEvidence(binding.launch_id, json.dumps(row))
            try:
                with SingleWriterLock(lease):
                    if row or monotonic() >= deadline:
                        return ProcessEvidence(
                            binding.launch_id, json.dumps(row) if row else None
                        )
                    stop = (
                        binding.shared_root
                        / "state"
                        / ("task-" + binding.task_id + ".stop")
                    )
                    if stop.exists():
                        return ProcessEvidence(binding.launch_id, None)
            except WriterLockError:
                pass
            Event().wait(0.1)
