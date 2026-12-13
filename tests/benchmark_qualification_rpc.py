"""Compare the same offline shared-runtime read/collect workload.

Run: python -m tests.benchmark_qualification_rpc

The compatibility path uses a synchronous Gateway RPC. The current path
uses the negotiated qualification lane on the same socket and account.
Only the fake Alpha-details read waits; no external network, model or POST.
"""
import json
import statistics
import time
from threading import Event, Thread
from unittest.mock import patch

from tests.test_qualification_rpc import QualificationRPCTests


def measure(*, enabled, iterations=3, delay=0.15):
    fixture = QualificationRPCTests()
    waits, reads, results = [], [], []
    try:
        fixture.setUp()
        gateway = fixture.connect()
        if not enabled:
            gateway.auth_info.pop("qualification_read_jobs_v1")
        runtime = fixture.task()
        request = fixture.client.request
        for index in range(iterations):
            entered = Event()
            errors, detail = [], []
            job = runtime.jobs.completed(
                {"case_key": "case", "run_id": "run", "batch_id": f"done_{index}",
                 "label": "production"},
                {"runner": {}, "results": [{"alpha_id": f"READ_BACK_{index}"}]},
            )
            before = len(fixture.client.calls)

            def slow(method, path, **kwargs):
                if path == "/alphas/A1":
                    entered.set()
                    time.sleep(delay)
                return request(method, path, **kwargs)

            def qualify():
                started = time.monotonic()
                try:
                    detail.append(gateway.call("get_alpha_details", **fixture.params))
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    reads.append((time.monotonic() - started) * 1000)

            with patch.object(fixture.client, "request", side_effect=slow):
                worker = Thread(target=qualify)
                worker.start()
                try:
                    if not entered.wait(5):
                        raise RuntimeError("fixture did not enter the qualification read")
                    started = time.monotonic()
                    collected = gateway.call("collect_simulation_job",
                                             job_ids=[job["job_id"]], wait_seconds=0)
                    waits.append((time.monotonic() - started) * 1000)
                finally:
                    worker.join(5)
            assert not worker.is_alive() and not errors
            assert collected["status"] == "COMPLETE"
            assert detail[0]["id"] == "A1"
            assert fixture.client.calls[before:] == [("GET", "/alphas/A1", None, None)]
            results.append(collected["result"]["results"])
        assert not any(method == "POST" for method, *_ in fixture.client.calls)
        return {"iterations": iterations, "collect_wait_ms": [round(v, 3) for v in waits],
                "collect_wait_p50_ms": round(statistics.median(waits), 3),
                "collect_wait_max_ms": round(max(waits), 3),
                "qualification_read_p50_ms": round(statistics.median(reads), 3),
                "alpha_detail_reads": len(fixture.client.calls),
                "results": results}
    finally:
        fixture.doCleanups()


def main():
    serial = measure(enabled=False)
    independent = measure(enabled=True)
    assert serial.pop("results") == independent.pop("results")
    assert serial["alpha_detail_reads"] == independent["alpha_detail_reads"] == 3
    print(json.dumps({"fixture": "shared runtime socket; synthetic read wait only",
                      "read_delay_ms": 150, "serial_rpc": serial,
                      "qualification_lane": independent}, indent=2))


if __name__ == "__main__":
    main()
