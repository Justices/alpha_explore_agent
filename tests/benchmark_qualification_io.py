"""Synthetic before/after isolation benchmark, never contacts a real provider.

Run: python -m tests.benchmark_qualification_io
Measures only overlap of an identical injected diagnostic read and model delay.
No speed threshold is asserted; this is not a BRAIN latency or throughput claim.
"""
import json
import statistics
import tempfile
import time
from pathlib import Path

from alpha_research.simulation.receipts import SimulationReadback
from alpha_research.workflows.regular.qualification_io import QualificationPrefetch, YearlyEvidence


def measure(root, *, enabled, groups=8, model_delay=0.03, read_delay=0.02):
    children = []
    receipts = {}
    for index in range(groups):
        child = root / str(index)
        child.mkdir(parents=True, exist_ok=True)
        path = child / "simulation_readback.json"
        row = {"alpha_id": f"SYNTHETIC-{index}"}
        path.write_text(json.dumps(row), encoding="utf-8")
        receipts[child] = SimulationReadback(json.dumps([row]), path)
        children.append(child)
    calls = []
    def read(child):
        calls.append(child)
        receipt = receipts[child]
        binding = YearlyEvidence.binding(child, receipt)
        time.sleep(read_delay)
        return YearlyEvidence.capture(binding, {receipt.rows[0]["alpha_id"]: {"records": [[2024, 0.2]]}})
    io = QualificationPrefetch(read if enabled else None, capacity=4)
    evidence = []
    waits = []
    started = time.monotonic()
    try:
        for child in children:
            io.offer(child)  # verified readback has arrived
            time.sleep(model_delay)  # identical synthetic next-packet latency
            waiting = time.monotonic()
            saved = io.take(child) or read(child)
            value = saved.match(child, receipts[child])
            waits.append((time.monotonic() - waiting) * 1000)
            evidence.append(value)
    finally:
        io.close()
    return {"elapsed_ms": round((time.monotonic() - started) * 1000, 3),
            "qualification_wait_p50_ms": round(statistics.median(waits), 3),
            "qualification_wait_max_ms": round(max(waits), 3),
            "diagnostic_reads": len(calls), "groups": groups, "evidence": evidence}


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        results = {name: [measure(root / f"{name}-{i}", enabled=enabled) for i in range(3)]
                   for name, enabled in (("serial", False), ("prefetch", True))}
    baseline = results["serial"][0]["evidence"]
    for rows in results.values():
        for row in rows:
            assert row.pop("evidence") == baseline
            assert row["diagnostic_reads"] == row["groups"]
    print(json.dumps({"fixture": "synthetic optional qualification I/O only",
                      "iterations": 3, "model_delay_ms": 30, "read_delay_ms": 20,
                      "results": results}, indent=2))


if __name__ == "__main__":
    main()
