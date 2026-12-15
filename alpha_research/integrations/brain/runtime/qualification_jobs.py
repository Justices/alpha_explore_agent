"""One task-owned qualification I/O lane, separate from simulation capacity.

Only the existing bound evidence-read operations can use this lane. Canonical
audit may persist its own receipt evidence, but never owns Case/Candidate
publication, model execution or platform mutations. No new account session.
"""
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import copy_context
from threading import Lock
from uuid import uuid4

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.simulation.ports import CaseBinding


QUALIFICATION_READ_OPERATIONS = frozenset({
    "get_alpha_details", "get_alpha_yearly_stats", "get_alpha_pnl",
    "check_local_self_correlation", "check_correlation", "audit_alphas",
})
BEGIN_QUALIFICATION_READ = "begin_qualification_read"
COLLECT_QUALIFICATION_READ = "collect_qualification_read"
QUALIFICATION_JOB_COMMANDS = frozenset({
    BEGIN_QUALIFICATION_READ, COLLECT_QUALIFICATION_READ,
})


class QualificationReadJobs:
    """A single outstanding operation; completed results also occupy the lane.

    The account's simulation executor is never used for qualification. The
    connection must collect or close its exact job before starting another.
    """

    def __init__(self, *, enabled):
        self.enabled = enabled
        self._lock = Lock()
        self._executor = None
        self._job = None
        self._sync_active = False
        self._closed = False

    def _check_idle(self):
        if self._closed or self._job is not None or self._sync_active:
            raise PlatformError("qualification lane is busy or closed")

    def run_sync(self, dispatch, command, params):
        # The same owner protects direct ordinary RPCs from racing an async
        # audit. Query-only runtimes retain their original synchronous path.
        if not self.enabled:
            return dispatch(command, params)
        with self._lock:
            self._check_idle()
            self._sync_active = True
        try:
            return dispatch(command, params)
        finally:
            with self._lock:
                self._sync_active = False

    def start(self, payload, dispatch):
        if (not self.enabled or set(payload) != {"operation", "params"}
                or not isinstance(payload["operation"], str)
                or payload["operation"] not in QUALIFICATION_READ_OPERATIONS
                or not isinstance(payload["params"], dict)
                or CaseBinding.from_params(payload["params"]) is None):
            raise PlatformError("qualification read requires an admitted bound operation")
        with self._lock:
            self._check_idle()
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1,
                                                    thread_name_prefix="brain-qualification")
            job_id = uuid4().hex
            future = self._executor.submit(copy_context().run, dispatch,
                                           payload["operation"], payload["params"])
            self._job = (job_id, future)
        return {"status": "SUBMITTED", "job_id": job_id}

    def collect(self, payload):
        if (not self.enabled or set(payload) not in ({"job_id"}, {"job_id", "wait_seconds"})
                or type(payload.get("wait_seconds", 0)) not in (int, float)
                or not 0 <= payload.get("wait_seconds", 0) <= 0.05):
            raise PlatformError("qualification job selection is invalid")
        with self._lock:
            if self._closed or self._job is None or payload["job_id"] != self._job[0]:
                raise PlatformError("unknown qualification job")
            job_id, future = self._job
            # A short bounded wait avoids adding a full polling interval to
            # fast local reads. The connection is never held for the job's
            # network timeout or correlation polling duration.
            if not future.done() and payload.get("wait_seconds", 0):
                wait((future,), timeout=payload["wait_seconds"])
            if not future.done():
                return {"status": "PENDING", "job_id": job_id}
            self._job = None
        # Preserve the original typed network/driver error through the
        # existing RPC envelope. Never replay the operation on failure.
        return {"status": "COMPLETE", "job_id": job_id, "result": future.result()}

    def close(self):
        with self._lock:
            self._closed = True
            executor = self._executor
        if executor is not None:
            # In-flight reads have the original transport bounds; keep the
            # task's lease until they finish, including on disconnect.
            executor.shutdown(wait=True, cancel_futures=True)
        with self._lock:
            self._job = None
