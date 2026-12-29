"""Keep an observed Location with its original sender until PostgreSQL has it."""

from copy import deepcopy
from dataclasses import dataclass
from threading import Lock

from alpha_research.domain.task_execution import TaskStorageError


@dataclass(frozen=True, repr=False)
class _Acknowledgement:
    store: object
    grant: object
    attempt: dict
    location: str
    status: int

    def deposit(self):
        # The original operation is idempotent by attempt, marker and exact
        # material. It also returns the original conflict ID on a lost reply.
        return self.store.retain_ack(self.grant, deepcopy(self.attempt), self.location, self.status)


class Acknowledgements:
    def __init__(self):
        self._lock = Lock()
        self._held = {}
        self._conflict = False

    def pending(self, launch_id=None):
        with self._lock:
            return tuple(ack.attempt["attempt_id"] for ack in self._held.values()
                         if launch_id is None or ack.grant.launch_id == launch_id)

    def blocked(self):
        with self._lock:
            return self._conflict or bool(self._held)

    def _save(self, key, ack):
        try:
            proof = ack.deposit()
            if not proof:
                raise TaskStorageError("EVIDENCE_UNAVAILABLE")
        except TaskStorageError as error:
            if error.code == "TRANSPORT_CONFLICT" and error.conflict_id:
                with self._lock:
                    self._conflict = True
                    self._held.pop(key, None)
            raise
        with self._lock:
            self._held.pop(key, None)
        return proof

    def retain(self, store, grant, attempt, location, status, *, from_transport):
        ack = _Acknowledgement(store, grant, deepcopy(attempt), location, status)
        key = grant, attempt["attempt_id"], attempt["marker_id"], location, status
        try:
            return self._save(key, ack)
        except Exception as error:
            if isinstance(error, TaskStorageError):
                if error.code == "TRANSPORT_CONFLICT" and error.conflict_id:
                    raise
                if not from_transport and error.code in {
                        "TASK_REJECTED", "TASK_CHANGED", "DATABASE_ACCESS_DENIED", "EVIDENCE_UNAVAILABLE"}:
                    # A rejected caller must not freeze a different sender.
                    raise
            with self._lock:
                self._held[key] = ack
            # One synchronous confirmation on a transient failure. Further
            # attempts belong to the original supervisor, never a new sender.
            if isinstance(error, TaskStorageError) and error.code in {
                    "DATABASE_UNAVAILABLE", "DATABASE_COMMIT_UNKNOWN", "COMMIT_UNKNOWN", "TRANSACTION_ABORTED"}:
                return self._save(key, ack)
            raise

    def confirm(self, launch_id):
        with self._lock:
            held = [(key, ack) for key, ack in self._held.items() if ack.grant.launch_id == launch_id]
        failure = None
        for key, ack in held:
            try:
                self._save(key, ack)
            except Exception as error:
                failure = failure or error
        if failure:
            raise failure
