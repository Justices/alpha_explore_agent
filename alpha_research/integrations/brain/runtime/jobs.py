"""Runtime job occupancy and isolated asynchronous collection."""
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait
from alpha_research.state.store import read_json
from alpha_research.state.task_workspace import platform_roots
from alpha_research.integrations.brain.common import PlatformError


class SimulationJobsMixin:
    def simulation_slots(self):
        """Count durable pending POST markers for this account and state root.

        Unknown outcomes keep their slots. A process exit is not a release.
        """
        account = self._account_namespace()
        markers = list(self._pending_post_markers(account))
        pending = len(markers)
        available = self.SLOT_LIMIT - pending
        if self._shared_state != self.state_root:
            own = sum(path.is_relative_to(self.root) for path, _ in markers)
            available = min(available, self._slot_allocation - own)
        return {"limit": self.SLOT_LIMIT, "pending": pending,
                "available": max(0, available)}


    def _pending_post_markers(self, account):
        for marker_path in (marker for root in platform_roots(self._shared_state)
                            for marker in (root / "cases").glob("*/sessions/*/batches/*.post_started.json")):
            marker = self._load(marker_path)
            if not isinstance(marker, dict):
                raise PlatformError("pending simulation marker is unreadable")
            if marker.get("account_namespace") not in (None, account):
                continue
            progress = read_json(marker_path.with_suffix("").with_suffix(".progress.json"))
            if (isinstance(progress, dict) and progress.get("status") == "COMPLETE"
                    and progress.get("request_sha256") == marker.get("request_sha256")
                    and marker.get("request_sha256")):
                continue
            yield marker_path, marker


    def enqueue_regular_batch(self, params):
        """Submit once and poll in a bounded worker with an explicit case identity."""
        if sum(not future.done() for future in self._simulation_jobs.values()) >= self._slot_allocation:
            raise PlatformError("collect an active simulation job before enqueueing more")
        return self._submit_regular_batch(params, canary=False, deferred=True)


    def _enqueue_finish(self, request, paths, progress):
        if self._simulation_executor is None:
            self._simulation_executor = ThreadPoolExecutor(
                max_workers=self.SLOT_LIMIT, thread_name_prefix="brain-simulation")
        job_id = "/".join(request[key] for key in ("case_key", "run_id", "batch_id", "label"))
        if job_id in self._simulation_jobs:
            raise PlatformError("simulation job already exists")
        # Isolate mutable case/audit state. HTTP authentication and the
        # underlying connection pool are still owned by the same client.
        worker = self.new_simulation_worker()
        worker._owns_client = False
        worker._snapshot_root = self._snapshot_root
        worker._shared_state = self._shared_state
        worker._stop_signals = self._stop_signals
        worker._slot_allocation = self._slot_allocation
        worker.set_case(request["case_key"], request["run_id"])
        future = self._simulation_executor.submit(worker._finish, request, paths, dict(progress))
        self._simulation_jobs[job_id] = future
        return {"status": "SUBMITTED", "job_id": job_id, "runner": self._metadata(paths)}


    def collect_simulation_job(self, params):
        """Collect whichever of the requested jobs finishes first; never repost."""
        ids = params.get("job_ids")
        if (not isinstance(ids, list) or not ids
                or any(not isinstance(key, str) or key not in self._simulation_jobs for key in ids)
                or len(set(ids)) != len(ids)):
            raise PlatformError("unknown or invalid simulation job selection")
        timeout = params.get("wait_seconds", 0)
        if type(timeout) not in (int, float) or not 0 <= timeout <= 30:
            raise PlatformError("simulation collect wait must be between 0 and 30 seconds")
        done, _ = wait([self._simulation_jobs[key] for key in ids],
                       timeout=timeout, return_when=FIRST_COMPLETED)
        if not done:
            return {"status": "PENDING"}
        job_id = next(key for key in ids if self._simulation_jobs[key] in done)
        future = self._simulation_jobs.pop(job_id)
        try:
            result = future.result()
        except Exception as exc:
            return {"status": "UNRESOLVED", "job_id": job_id,
                    "error_type": type(exc).__name__}
        return {"status": "COMPLETE", "job_id": job_id, "result": result}
