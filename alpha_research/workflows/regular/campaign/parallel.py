"""Bounded Dataset dispatch. Only the coordinator touches Campaign state."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context


MAX_DATASET_WORKERS = 8


class DatasetWorkers:
    def __init__(self, batches, *, enabled):
        self.fork = getattr(batches, "for_dataset", None) if enabled else None
        self.jobs = {}
        self.round_datasets = set()
        self.executor = None

    def __enter__(self):
        if callable(self.fork):
            self.executor = ThreadPoolExecutor(max_workers=MAX_DATASET_WORKERS,
                                               thread_name_prefix="regular-dataset")
        return self

    def __exit__(self, *_):
        if self.executor:
            # An interrupted job keeps its reservation for normal reconciliation.
            self.executor.shutdown(wait=True, cancel_futures=True)

    def should_collect(self, campaign, pending, held):
        if not self.jobs:
            return False
        if len(self.jobs) >= MAX_DATASET_WORKERS:
            return True
        if pending:
            index = pending["item_index"]
        elif held is not None:
            index = campaign.schedule[held - 1]
        elif campaign.started_count < campaign.attempt_limit:
            index = campaign.schedule[campaign.started_count]
        else:
            return True
        return campaign.items[index]["dataset_id"] in self.round_datasets

    def submit(self, attempt, dataset, worker, operation):
        future = self.executor.submit(copy_context().run, operation)
        self.jobs[future] = (attempt, worker)
        self.round_datasets.add(dataset)

    def collect(self, campaign):
        done, _ = wait(self.jobs, return_when=FIRST_COMPLETED)
        future = next(iter(done))
        attempt, worker = self.jobs.pop(future)
        entry = campaign.take_running(attempt)
        if not self.jobs:
            self.round_datasets.clear()
        return future, worker, entry
