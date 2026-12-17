"""FIFO research slot reservations; remote capacity is governed by POST evidence."""

from alpha_research.domain.simulation_limits import MAX_SLOTS
from collections import deque
from threading import Condition
from time import monotonic


class SlotAdmissionError(RuntimeError):
    pass


class SlotAllocator:
    def __init__(self, limit=MAX_SLOTS):
        self.limit = limit
        self._condition = Condition()
        self._waiting = deque()
        self._active = {}
        self._closed = False

    def acquire(self, task, slots, *, timeout=1200, stopped=lambda: False, cognition=False):
        if (type(slots) is not int or type(cognition) is not bool
                or (slots != 0 if cognition else not 1 <= slots <= self.limit)):
            raise SlotAdmissionError("invalid research slot allocation")
        ticket = (task, slots)
        deadline = monotonic() + timeout
        with self._condition:
            if (
                self._closed
                or task in self._active
                or any(t[0] == task for t in self._waiting)
            ):
                raise SlotAdmissionError(
                    "research allocation unavailable or duplicated"
                )
            self._waiting.append(ticket)
            try:
                while True:
                    if self._closed or stopped():
                        raise SlotAdmissionError("research admission stopped")
                    eligible = next((item for item in self._waiting
                                     if (item[1] == 0) == cognition), None)
                    if (eligible == ticket
                            and (sum(value == 0 for value in self._active.values()) < 2 if cognition
                                 else sum(self._active.values()) + slots <= self.limit)):
                        self._active[task] = slots
                        return
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise SlotAdmissionError("research slot admission timed out")
                    self._condition.wait(min(remaining, 0.5))
            finally:
                self._waiting.remove(ticket)
                self._condition.notify_all()

    def release(self, task):
        with self._condition:
            self._active.pop(task, None)
            self._condition.notify_all()

    def snapshot(self):
        with self._condition:
            return {
                "limit": self.limit,
                "reserved": sum(self._active.values()),
                "allocations": dict(self._active),
                "waiting": [
                    {"task_id": task, "slots": slots} for task, slots in self._waiting
                ],
            }

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()


def effective_capacity(allocations, platform, limit=MAX_SLOTS):
    """Unowned durable POSTs keep physical slots even after a child exits."""
    by_task = platform["by_task"]
    legacy = max(0, platform["pending"] - sum(by_task.values()))
    used = legacy + sum(
        max(allocations.get(task, 0), by_task.get(task, 0))
        for task in set(allocations) | set(by_task)
    )
    return max(0, limit - used)


def can_allocate(task, slots, allocations, platform, limit=MAX_SLOTS):
    if task in allocations:
        return False
    if slots == 0:
        return sum(value == 0 for value in allocations.values()) < 2 and not platform["by_task"].get(task, 0)
    if sum(allocations.values()) + slots > limit:
        return False
    # Recovery may reclaim its own already occupied remote slots. It cannot
    # take another task's unresolved capacity or exceed the global quota.
    incremental = max(0, slots - platform["by_task"].get(task, 0))
    return incremental <= effective_capacity(allocations, platform, limit)
