"""Local ownership of simultaneous Regular Campaign provider waits."""
from contextlib import contextmanager
from threading import BoundedSemaphore, Lock



FIELD_WORKERS = 4
MODEL_WORKERS = 8


def decision_lane(request, *, batch_key=None):
    """Only independent field requests may overlap within one Dataset."""
    dataset = request.identity.campaign_dataset_id
    if not dataset:
        return None
    if request.task == "analyze_field_semantics" and batch_key is not None:
        index = request.context.get("round_index")
        if type(index) is int and index >= 0:
            return f"{dataset}:field:{index % FIELD_WORKERS}"
    return dataset


class CampaignCalls:
    def __init__(self):
        self.capacity = BoundedSemaphore(MODEL_WORKERS)
        self._guard = Lock()
        self._lanes = {}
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

    def live_fields(self, request, *, batch_key=None):
        """Read only this service's active waits while the caller holds its journal lock."""
        if request.task != "analyze_field_semantics":
            return frozenset()
        key = request.identity if batch_key is None else (request.identity, batch_key)
        return frozenset(self._live.get(key, ()))

    @contextmanager
    def provider_wait(self, journal_lock, request, call_id, *, batch_key=None):
        if decision_lane(request, batch_key=batch_key) is None:
            yield
            return
        identity = request.identity if batch_key is None else (request.identity, batch_key)
        field = request.task == "analyze_field_semantics" and batch_key is not None
        if field:
            self._live.setdefault(identity, set()).add(call_id)
        # Keep the caller's execution lease while releasing only the short journal lock.
        journal_lock.release()
        try:
            yield
        finally:
            journal_lock.acquire()
            if field:
                self._live[identity].remove(call_id)
                if not self._live[identity]:
                    del self._live[identity]
