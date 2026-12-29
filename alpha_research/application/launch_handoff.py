"""The original supervisor keeps one non-transferable handoff for each claimed generation."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Lock, Thread
from time import monotonic
from uuid import uuid4


class DeliveryGate:
    """A launch owns one handoff per durable operation, never the network wait."""

    def __init__(self, lock, revoked):
        self._lock = lock
        self._revoked = revoked
        self._stopped = False
        self._used = set()
        self._active = set()

    def revoke(self):
        with self._lock:
            self._stopped = True

    def revoked(self):
        with self._lock:
            return self._stopped or self._revoked()

    @contextmanager
    def handoff(self, kind, reference):
        key = kind, reference
        with self._lock:
            granted = bool(reference) and not self._stopped and key not in self._used and not self._revoked()
            if granted:
                self._used.add(key)
                self._active.add(key)
        try:
            yield granted
        finally:
            if granted:
                with self._lock:
                    self._active.remove(key)

    def inflight(self):
        with self._lock:
            return tuple(dict(kind=kind, reference=ref) for kind, ref in sorted(self._active))


class Handoff:
    """Revoking an unclaimed start and entering its target are mutually exclusive."""

    def __init__(self):
        self._lock = Lock()
        self._claimed = False
        self._revoked = False
        self.thread = None

    def start(self, name, action):
        def enter():
            with self._lock:
                if self._revoked or self._claimed:
                    return
                self._claimed = True
            action()

        try:
            self.thread = Thread(target=enter, name=name)
            self.thread.start()
            return True
        except BaseException:
            with self._lock:
                if self._claimed:
                    return True
                self._revoked = True
                return False

    def finished(self):
        with self._lock:
            return self._revoked or (self._claimed and not self.thread.is_alive())


@dataclass
class Launch:
    row: dict
    epoch: int
    delivery: DeliveryGate
    lease: object = field(default_factory=uuid4, repr=False)
    stage: str = "claim"
    supervisor: Handoff = field(default_factory=Handoff)
    worker: Handoff = field(default_factory=Handoff)
    receipt: dict | None = None
    process_id: int | None = None
    outcome: bool = False
    error: str | None = None
    error_since: float | None = None
    observed_slots: int | None = None

    @property
    def task(self):
        return self.row["task_id"]

    def failed(self, reason):
        self.error = reason
        if self.error_since is None:
            self.error_since = monotonic()

    def confirmed(self):
        self.error = self.error_since = None

    def report(self):
        return dict(task_id=self.task, launch_id=self.row["launch_id"], stage=self.stage,
                    reserved_slots=self.row.get("reserved_slots", self.observed_slots), reason=self.error,
                    inflight=self.delivery.inflight())

    def witness(self, runtime, *, exited):
        record = dict(task_id=self.task, launch_id=self.row["launch_id"], runtime_id=runtime,
                      runtime_epoch=self.epoch, process_id=self.process_id)
        if exited:
            record.update(kind="launch_exit", reason="worker joined", exit_code=0 if self.outcome else 1)
        else:
            record.update(kind="launch_isolation", reason="unclaimed start revoked", fence_id=uuid4().hex)
        self.receipt = record
        self.stage = "close"
