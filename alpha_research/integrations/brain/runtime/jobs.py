"""One task's asynchronous jobs; executor and HTTP ownership stay with the account."""

from concurrent.futures import Future, FIRST_COMPLETED, wait
from threading import RLock

from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError, PlatformSimulationError
from alpha_research.observability import get_logger, failure_detail, bind_log_context
from alpha_research.integrations.brain.runtime.observations import bind_observations

logger = get_logger(__name__)


class SimulationJobs:
    def __init__(self, executor, capacity):
        self.executor = executor
        self.capacity = capacity
        self._futures = {}
        self._lock = RLock()
        self._closed = False

    @property
    def active_count(self):
        with self._lock:
            return sum(not future.done() for future in self._futures.values())

    def _register(self, request, create):
        job_id = "/".join(
            request[key] for key in ("case_key", "run_id", "batch_id", "label")
        )
        with self._lock:
            if self._closed or job_id in self._futures:
                raise PlatformError("simulation job already exists or task is closed")
            if self.active_count >= self.capacity:
                raise PlatformError(
                    "collect an active simulation job before enqueueing more"
                )
            self._futures[job_id] = create()
        return job_id

    def enqueue(self, collector, request, paths, progress, *, before_start=None):
        def create():
            # Registration validates duplicates and capacity before any POST.
            if before_start is not None:
                before_start()
            # Carry the exact task's diagnostic and metric owners, not its
            # business context; capacity/admission remain unchanged.
            return self.executor.submit(bind_observations(bind_log_context(collector.finish)),
                                        request, paths, dict(progress))

        job_id = self._register(request, create)
        logger.info("Simulation 异步收集任务已登记 batch_id=%s", request["batch_id"])
        return {
            "status": "SUBMITTED",
            "job_id": job_id,
            "runner": collector.workspace.metadata(paths),
        }

    def completed(self, request, result):
        future = Future()
        future.set_result(result)
        job_id = self._register(request, lambda: future)
        return {"status": "SUBMITTED", "job_id": job_id, "runner": result["runner"]}

    def collect(self, params):
        ids = params.get("job_ids")
        timeout = params.get("wait_seconds", 0)
        with self._lock:
            if (
                not isinstance(ids, list)
                or not ids
                or any(
                    not isinstance(key, str) or key not in self._futures for key in ids
                )
                or len(set(ids)) != len(ids)
            ):
                raise PlatformError("unknown or invalid simulation job selection")
            futures = {key: self._futures[key] for key in ids}
        if type(timeout) not in (int, float) or not 0 <= timeout <= 30:
            raise PlatformError(
                "simulation collect wait must be between 0 and 30 seconds"
            )
        done, _ = wait(
            list(futures.values()), timeout=timeout, return_when=FIRST_COMPLETED
        )
        if not done:
            return {"status": "PENDING"}
        job_id = next(key for key in ids if futures[key] in done)
        with self._lock:
            future = self._futures.pop(job_id)
        try:
            result = future.result()
        except Exception as exc:
            logger.warning("Simulation 异步收集未决 error=%s", failure_detail(exc))
            return {
                "status": "UNRESOLVED",
                "job_id": job_id,
                "error_type": type(exc).__name__,
                **({"error_code": exc.recovery_code} if isinstance(exc, PlatformNetworkError) else {}),
                **({"error_code": exc.code} if isinstance(exc, PlatformSimulationError) else {}),
            }
        logger.info("Simulation 异步收集完成")
        return {"status": "COMPLETE", "job_id": job_id, "result": result}

    def close(self):
        with self._lock:
            self._closed = True
            pending = list(self._futures.values())
        if pending:
            wait(pending)
