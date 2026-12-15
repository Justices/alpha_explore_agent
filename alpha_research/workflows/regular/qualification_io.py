"""Bounded, optional qualification I/O; no state writes or gate decisions."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from threading import Lock
import time

from alpha_research.progress import write_pipeline_progress


@dataclass(frozen=True)
class YearlyEvidence:
    source: tuple
    rows_json: str
    captured_at: float

    @staticmethod
    def binding(batch_dir, receipt):
        return (str(Path(batch_dir).resolve()),
                hashlib.sha256(receipt.receipt_ref.read_bytes()).hexdigest(),
                hashlib.sha256(receipt.rows_json.encode("utf-8")).hexdigest(),
                tuple(row["alpha_id"] for row in receipt.rows))

    @classmethod
    def capture(cls, binding, rows):
        if not isinstance(rows, dict) or set(rows) != set(binding[3]):
            raise ValueError("yearly evidence does not match the verified Alpha IDs")
        return cls(binding, json.dumps(rows, allow_nan=False), time.monotonic())

    def match(self, batch_dir, receipt):
        # Optional statistics are not admission evidence. Expired or mismatched
        # data is read synchronously through the original bound platform port.
        if self.source != self.binding(batch_dir, receipt) or time.monotonic() - self.captured_at > 60:
            return None
        return {key: value for key, value in json.loads(self.rows_json).items()
                if not (isinstance(value, dict) and value.get("status") == "unresolved")}


class QualificationPrefetch:
    """At most two readers per task; bounded pending+completed evidence.

    Offer never waits for the network or queue space. Only the research owner
    consumes evidence; failure is an optional cache miss, not a simulation error.
    """

    def __init__(self, reader, *, capacity):
        self.reader = reader
        self.capacity = capacity
        self._lock = Lock()
        self._executor = None
        self._futures = {}
        self._closed = False

    def _read(self, child):
        started = time.monotonic()
        result = self.reader(child)
        write_pipeline_progress("资格年度统计预取完成", phase="qualification_io_ready",
                                workflow="regular", metrics={
                                    "elapsed_ms": round((time.monotonic() - started) * 1000, 3)})
        return result

    def offer(self, child):
        if self.reader is None:
            return False
        with self._lock:
            if self._closed or child in self._futures or len(self._futures) >= self.capacity:
                return False
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=min(2, self.capacity),
                                                    thread_name_prefix="qualification-io")
            try:
                self._futures[child] = self._executor.submit(copy_context().run, self._read, child)
            except RuntimeError:
                # Executor start/shutdown failures cannot invalidate a readback.
                return False
            return True

    def ready(self, child):
        """Do not block the model producer at a packet boundary on optional I/O."""
        with self._lock:
            future = self._futures.get(child)
            return future is None or future.done()

    def take(self, child):
        with self._lock:
            future = self._futures.get(child)
        if future is None:
            return None
        try:
            value = future.result()
            return value if isinstance(value, YearlyEvidence) else None
        except Exception:
            return None
        finally:
            with self._lock:
                self._futures.pop(child, None)

    def close(self):
        with self._lock:
            self._closed = True
            executor = self._executor
        if executor is not None:
            # Cancel unscheduled optional reads; retain finished evidence for
            # the final serial qualification pass. Join in-flight HTTP reads.
            executor.shutdown(wait=True, cancel_futures=True)
