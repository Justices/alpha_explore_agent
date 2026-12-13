"""Fixed native Super / Super-source Optimization offline timing fixture.

Real workflow, control, intent and readback persistence. Reuses the verified
offline scripted gateway/model/qualification boundary; no real endpoints.
This is a single-version baseline, not a historical performance comparison.
"""
from collections import Counter
import json
import time
from copy import deepcopy
from unittest.mock import patch

from alpha_research.application.queries.progress import observed_pipeline_metrics
from alpha_research.progress import progress_destination
from alpha_research.errors import ResearchControlError
from tests import test_full_mock_orchestration as fixture_module


MODEL_DELAY = 0.02
SIMULATION_DELAY = 0.08


class TimedGateway(fixture_module.ScriptedGateway):
    def __init__(self, *, lost_response=False):
        super().__init__(fail_simulation=lost_response)
        self.simulation_started = None

    def call(self, command, **kwargs):
        if command == "simulate_super":
            self.simulation_started = time.monotonic()
            time.sleep(SIMULATION_DELAY)
        return super().call(command, **kwargs)


def measure(workflow, *, lost_response=False):
    fixture = fixture_module.FullMockWorkflowTests()
    try:
        fixture.setUp()
        gateway = TimedGateway(lost_response=lost_response)
        source = deepcopy(gateway.source)
        model_calls = []
        log = fixture.root / "benchmark-progress.jsonl"
        original = fixture_module.ScriptedRecorder

        class TimedRecorder(original):
            def invoke(self, request):
                model_calls.append(request.task)
                time.sleep(MODEL_DELAY)
                return super().invoke(request)

        started = time.monotonic()
        with patch.object(fixture_module, "ScriptedRecorder", TimedRecorder), progress_destination(log):
            runner, task, result, gateway = fixture._run(workflow, gateway)
        elapsed = time.monotonic() - started
        assert gateway.simulation_started is not None
        assert gateway.calls.count("simulate_super") == 1
        assert "submit_alpha" not in gateway.calls
        assert gateway.source == source
        intents = list(fixture.root.rglob("*simulation_intent.json"))
        assert len(intents) == 1
        intent = json.loads(intents[0].read_text(encoding="utf-8"))
        intent_bytes = intents[0].read_bytes()
        if lost_response:
            assert result["status"] == "BLOCKED", (result.get("failure"), fixture.last_error)
            assert result["budget"]["reserved"] == 1
            with fixture.assertRaises(ResearchControlError):
                runner.resume(task["task_id"])
        else:
            assert result["status"] == "COMPLETED", (result.get("failure"), fixture.last_error)
            assert result["budget"]["used"] == 1
            assert intent["status"] == "READ_BACK"
            assert result["result"]["pool"]["candidate_count"] == 0
            if workflow == "optimization":
                assert result["checkpoints"]["execute"]["source_unchanged_verified"]
            assert runner.resume(task["task_id"]) == result
        assert gateway.calls.count("simulate_super") == 1
        assert intents[0].read_bytes() == intent_bytes
        events = ([json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
                  if log.is_file() else [])
        metrics = observed_pipeline_metrics(events)
        metrics["scope"] = "complete_synthetic_native_fixture_log"
        files = [p for p in fixture.root.rglob("*") if p.is_file() and not p.is_symlink()]
        return {"workflow": workflow, "source_family": "SUPER" if workflow == "optimization" else None,
                "fault": "lost_response" if lost_response else None,
                "status": result["status"], "intent_status": intent["status"],
                "elapsed_ms": round(elapsed * 1000, 3),
                "first_mock_simulation_ms": round((gateway.simulation_started - started) * 1000, 3),
                "model_calls": dict(Counter(model_calls)),
                "gateway_calls": dict(Counter(gateway.calls)),
                "budget": result["budget"], "observed_metrics": metrics,
                "persisted_files": len(files), "persisted_bytes": sum(p.stat().st_size for p in files)}
    finally:
        fixture.doCleanups()


def main():
    print(json.dumps({"fixture": "native real workflows, scripted offline boundaries",
                      "model_delay_ms": MODEL_DELAY * 1000,
                      "simulation_delay_ms": SIMULATION_DELAY * 1000,
                      "results": [measure(workflow, lost_response=lost)
                                  for workflow in ("super", "optimization")
                                  for lost in (False, True)]}, indent=2))


if __name__ == "__main__":
    main()
