"""Local ownership of simultaneous Regular Campaign provider waits."""
from contextlib import contextmanager
from threading import BoundedSemaphore, Lock


MODEL_WORKERS = 8


class CampaignCalls:
    def __init__(self):
        self.capacity = BoundedSemaphore(MODEL_WORKERS)
        self._guard = Lock()
        self._datasets = {}

    @contextmanager
    def admit(self, research_id, dataset_id):
        if dataset_id is None:
            yield
            return
        with self._guard:
            gate = self._datasets.setdefault((research_id, dataset_id), Lock())
        with gate, self.capacity:
            yield
