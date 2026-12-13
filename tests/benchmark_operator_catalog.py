"""Offline cold/warm operator catalog benchmark using the actual account Runtime.

Run with python -m tests.benchmark_operator_catalog. FakeClient replaces only
the platform transport. Durations include local IO, evidence checks and
binding publication; no platform latency, real simulation or model call.
"""
import json
from statistics import median
from time import perf_counter
from unittest.mock import patch

from alpha_research.state.store import StopSignals
from tests.test_catalog_on_demand import CatalogOnDemandTests


def benchmark(cases=24):
    if type(cases) is not int or cases < 1:
        raise ValueError("cases must be a positive integer")
    fixture = CatalogOnDemandTests()
    try:
        fixture.setUp()
        task = fixture.task("operator-benchmark-first")
        repository = fixture.account.snapshots
        expected = None
        phases = {}

        def measure(name, owner, case_keys, expected_gets, expected_archives,
                    expected_pin_reads):
            nonlocal expected
            before = len(fixture.client.calls)
            durations = []
            with patch.object(repository, "_pins", wraps=repository._pins) as pins, \
                    patch.object(repository, "archive", wraps=repository.archive) as archive:
                for case in case_keys:
                    started = perf_counter()
                    rows = fixture.read(owner, "get_operators", {}, case=case)
                    durations.append((perf_counter() - started) * 1000)
                    if expected is None:
                        expected = rows
                    else:
                        fixture.assertEqual(rows, expected)
                calls = [call[:2] for call in fixture.client.calls[before:]]
                fixture.assertEqual(calls, [("GET", "/operators")] * expected_gets)
                fixture.assertEqual(archive.call_count, expected_archives)
                fixture.assertEqual(pins.call_count, expected_pin_reads)
                phases[name] = {
                    "reads": len(durations),
                    "fake_operator_gets": len(calls),
                    "archive_invocations": archive.call_count,
                    "pin_journal_reads": pins.call_count,
                    "total_ms": round(sum(durations), 3),
                    "p50_ms": round(median(durations), 3),
                    "max_ms": round(max(durations), 3),
                }

        measure("cold_first_case", task, ["case_1"], 1, 1, 4)
        measure("same_case_hot", task, ["case_1"] * cases, 0, 0, cases)
        measure("new_case_task_pin", task,
                [f"case_{number}" for number in range(2, cases + 2)],
                0, 0, 3 * cases)
        other = fixture.task("operator-benchmark-second")
        measure("new_task_shared_warm", other, ["case_1"], 0, 1, 4)
        binding = task.binding
        task.close()
        # Reconnect with the original persistent task identity, as in recovery.
        reopened = fixture.account.open_task(
            binding, stop_signals=StopSignals(binding.state_root)
        )
        measure("reconnected_task_pin", reopened, [f"case_{cases + 2}"], 0, 0, 3)
        return {"fixture": "account_runtime_fake_client", "cases_per_hot_phase": cases,
                "operator_rows": len(expected), "phases": phases}
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    print(json.dumps(benchmark(), ensure_ascii=False, indent=2))
