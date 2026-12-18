"""Local ownership of simultaneous Regular Campaign provider waits."""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import BoundedSemaphore, Lock

from alpha_research.state.writer_lock import SingleWriterLock


FIELD_WORKERS = 4
MODEL_WORKERS = 8
_admission = ContextVar("campaign_field_admission", default=None)


def concurrent_fields(research_id, dataset_id):
    """No exemption survives the current service's reservation or a restart."""
    admission = _admission.get()
    if admission and admission[:2] == (research_id, dataset_id):
        return admission[2]
    return frozenset()


def decision_lane(request):
    """Only independent field requests may overlap within one Dataset."""
    dataset = request.identity.campaign_dataset_id
    if not dataset:
        return None
    if request.task == "analyze_field_semantics" and request.identity.batch_dir:
        index = request.context.get("round_index")
        if type(index) is int and index >= 0:
            return f"{dataset}:field:{index % FIELD_WORKERS}"
    return dataset


class CampaignCalls:
    def __init__(self):
        self.capacity = BoundedSemaphore(MODEL_WORKERS)
        self._guard = Lock()
        self._lanes = {}
        self._leases = {}
        self._live = {}

    @contextmanager
    def admit(self, research_id, lane):
        if lane is None:
            yield
            return
        with self._guard:
            gate = self._lanes.setdefault((research_id, lane), Lock())
        with gate, self.capacity:
            yield

    @contextmanager
    def lease(self, path, owner):
        # Called under the service's journal lock. Another process or another
        # invocation service still has to acquire the original OS writer lock.
        if owner is None:
            with SingleWriterLock(path):
                yield
            return
        key = (path, owner)
        if key not in self._leases:
            lock = SingleWriterLock(path)
            lock.__enter__()
            self._leases[key] = [lock, 0]
        self._leases[key][1] += 1
        try:
            yield
        finally:
            self._leases[key][1] -= 1
            if self._leases[key][1] == 0:
                lock, _ = self._leases.pop(key)
                lock.__exit__(None, None, None)

    @contextmanager
    def reserving(self, request):
        identity = request.identity
        if request.task != "analyze_field_semantics" or identity not in self._live:
            yield
            return
        token = _admission.set((identity.research_id, identity.campaign_dataset_id,
                                frozenset(self._live[identity])))
        try:
            yield
        finally:
            _admission.reset(token)

    @contextmanager
    def provider_wait(self, journal_lock, request, call_id):
        if decision_lane(request) is None:
            yield
            return
        identity = request.identity
        field = request.task == "analyze_field_semantics" and identity.batch_dir
        if field:
            self._live.setdefault(identity, set()).add(call_id)
        # The intent is durable, and the OS leases stay held across the wait.
        journal_lock.release()
        try:
            yield
        finally:
            journal_lock.acquire()
            if field:
                self._live[identity].remove(call_id)
                if not self._live[identity]:
                    del self._live[identity]
