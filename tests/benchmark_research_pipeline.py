"""Fixed offline end-to-end Regular fixture, serial vs deferred.

Uses the real current research services, model journal, durable field plans,
simulation coordinator, qualification and attribution. Only external model
and platform ports are synthetic. No actual credentials, network or POST.
"""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
import time

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.regular_composition import build_regular_batch_runner
from alpha_research.application.queries.progress import observed_pipeline_metrics
from alpha_research.config import default_config
from alpha_research.orchestration.execution.regular_rehearsal import (
    RegularRehearsalGateway, RegularRehearsalModel,
)
from alpha_research.progress import progress_destination
from alpha_research.state.records import offline_mock_record_scope
from alpha_research.state.store import read_json
from alpha_research.workflows.regular.batch_context import BatchSpec


FIELDS = [f"signal_{index:02d}" for index in range(24)]
SLOTS = 2
MODEL_DELAY = 0.02
SIM_DELAY = 0.08


class TimedModel(RegularRehearsalModel):
    def complete(self, invocation):
        time.sleep(MODEL_DELAY)
        result = super().complete(invocation)
        # Deliberately synthetic provider-reported usage; not a token estimate.
        return ProviderResponse.create(result.decision, model="fixed-offline",
                                       usage={"prompt_tokens": 100, "completion_tokens": 20})


class TimedGateway(RegularRehearsalGateway):
    def __init__(self, root, *, deferred):
        super().__init__(root, region="USA", dataset_ids=["synthetic"],
                         category="OTHER", field_ids=FIELDS)
        self.supports_deferred_simulations = deferred
        self._lock = RLock()
        self.jobs = {}
        self.intervals = []
        self.wall_intervals = []
        self.first_post_wall = None
        self.first_post = None
        self.max_occupied = 0

    def call(self, command, **params):
        if command in {"simulate_batch", "enqueue_regular_batch"}:
            with self._lock:
                started = time.monotonic()
                wall_started = time.time()
                if self.first_post is None:
                    self.first_post = started
                    self.first_post_wall = datetime.now().astimezone()
                if len(self.jobs) >= SLOTS:
                    raise AssertionError("fixture slot quota exceeded")
                result = super().call("simulate_batch", **params)
                ready = time.monotonic() + SIM_DELAY
                self.intervals.append((started, ready))
                self.wall_intervals.append((wall_started, wall_started + ready - started))
                self.max_occupied = max(self.max_occupied, len(self.jobs) + 1)
                if command == "enqueue_regular_batch":
                    job_id = params["batch_id"]
                    self.jobs[job_id] = (ready, result)
                    return {"status": "SUBMITTED", "job_id": job_id}
            time.sleep(max(0, ready - time.monotonic()))
            return result
        if command == "simulation_slots":
            with self._lock:
                self.calls.append(command)
                return {"limit": 8, "pending": len(self.jobs),
                        "available": SLOTS - len(self.jobs)}
        if command == "collect_simulation_job":
            with self._lock:
                self.calls.append(command)
                ids = params["job_ids"]
                next_ready = min(self.jobs[key][0] for key in ids)
            time.sleep(min(params.get("wait_seconds", 0), max(0, next_ready - time.monotonic())))
            with self._lock:
                for key in ids:
                    ready, result = self.jobs[key]
                    if time.monotonic() >= ready:
                        del self.jobs[key]
                        return {"status": "COMPLETE", "job_id": key, "result": result}
                return {"status": "PENDING"}
        with self._lock:
            return super().call(command, **params)


def published_demand_metrics(events, intervals, slots):
    """Integrate fixture-only synthetic service and published group backlog.

    Every published group in this fixture is eventually admitted exactly once;
    this retrospective condition is not an online admission rule. Log wall
    timestamps are millisecond resolution; abort on inconsistent ordering.
    """
    timeline = {}
    def add(at, published=0, posted=0, completed=0):
        row = timeline.setdefault(at, [0, 0, 0])
        row[0] += published
        row[1] += posted
        row[2] += completed

    for event in events:
        if event.get("phase") == "groups_published":
            count = event["metrics"]["groups"]
            if count:
                add(datetime.fromisoformat(event["time"]).timestamp(), published=count)
    for begin, end in intervals:
        assert end >= begin
        add(begin, posted=1)
        add(end, completed=1)
    backlog = busy = 0
    busy_seconds = idle_demand_seconds = backlog_seconds = 0.0
    previous = None
    for at, (published, posted, completed) in sorted(timeline.items()):
        if previous is not None:
            delta = at - previous
            busy_seconds += delta * busy
            backlog_seconds += delta * backlog
            idle_demand_seconds += delta * min(backlog, slots - busy)
        backlog += published - posted
        busy += posted - completed
        assert backlog >= 0 and 0 <= busy <= slots
        previous = at
    assert backlog == busy == 0
    denominator = busy_seconds + idle_demand_seconds
    return {"scope": "synthetic_eventually_admitted_published_groups",
            "synthetic_service_slot_seconds": round(busy_seconds, 6),
            "idle_slot_seconds_with_published_demand": round(idle_demand_seconds, 6),
            "published_backlog_group_seconds": round(backlog_seconds, 6),
            "demand_conditioned_slot_utilization": round(busy_seconds / denominator, 6)
            if denominator else None}


def measure(root, *, deferred, ppa=False):
    root.mkdir(parents=True)
    gateway = TimedGateway(root, deferred=deferred)
    model = TimedModel(FIELDS)
    config = default_config()
    config["scope"].update(region="USA", delay=1)
    agent = build_regular_batch_runner(gateway, model, config, root / "runs",
                                       simulation_slots=SLOTS)
    log = root / "progress.jsonl"
    started = time.monotonic()
    with offline_mock_record_scope(), progress_destination(log):
        result = agent.execute(BatchSpec("fixed synthetic signal research", dataset_id="synthetic",
                                         field_research=True, ppa_profile=ppa))
    duration = time.monotonic() - started
    assert not gateway.jobs
    parent = Path(result["batch_dir"])
    plan = read_json(parent / "field_research_plan.json")
    children = result["child_batches"]
    assert plan["generation_complete"]
    assert len(result["alpha_ids"]) == len(FIELDS)
    assert len(children) == len(plan["groups"])
    assert all(row["attribution_status"] == "complete" for row in children)
    assert all(read_json(Path(row["batch_dir"]) / "simulation_intent.json")["status"] == "READ_BACK"
               for row in children)
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    first_ready = next(row for row in events if row.get("phase") == "groups_published"
                       and row["metrics"]["groups"] > 0)
    first_post = gateway.first_post
    first_ready_at = datetime.fromisoformat(first_ready["time"])
    # Millisecond wall-clock observation; it is not provider POST latency.
    first_ready_to_post = max(0, (gateway.first_post_wall - first_ready_at).total_seconds() * 1000)
    usage = observed_pipeline_metrics(events)
    # The same aggregation is used by Workbench on its bounded recent window;
    # here we explicitly pass the complete fixture log.
    usage["scope"] = "complete_synthetic_fixture_log"
    files = [p for p in root.rglob("*") if p.is_file() and not p.is_symlink()]
    occupied_seconds = sum(end - begin for begin, end in gateway.intervals)
    expression_gate = []
    for child in children:
        saved = read_json(Path(child["batch_dir"]) / "results.json")
        prereg = read_json(Path(child["batch_dir"]) / "prereg.json")
        expression_gate.extend((variant["expression"], saved["gate"][alpha]["status"])
                               for variant, alpha in zip(prereg["variants"], saved["alpha_ids"], strict=True))
    return {"profile": "PPA" if ppa else "Regular",
            "elapsed_ms": round(duration * 1000, 3),
            "first_post_ms": round((first_post - started) * 1000, 3),
            "first_group_ready_to_post_ms": round(first_ready_to_post, 3),
            "synthetic_service_slot_seconds": round(occupied_seconds, 6),
            "whole_run_reserved_slot_utilization": round(occupied_seconds / (duration * SLOTS), 6),
            "max_occupied": gateway.max_occupied,
            "published_demand": published_demand_metrics(events, gateway.wall_intervals, SLOTS),
            "groups": len(plan["groups"]), "expressions": len(result["alpha_ids"]),
            "expressions_per_second": round(len(result["alpha_ids"]) / duration, 3),
            "model_calls_by_task": dict(Counter(model.calls)),
            "mock_gateway_calls": dict(Counter(gateway.calls)),
            "persisted_files": len(files), "persisted_bytes": sum(p.stat().st_size for p in files),
            "observed_metrics": usage, "expression_gate": sorted(expression_gate)}


def main():
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        output = {}
        for ppa in (False, True):
            name = "ppa" if ppa else "regular"
            serial = measure(root / (name + "-serial"), deferred=False, ppa=ppa)
            deferred = measure(root / (name + "-deferred"), deferred=True, ppa=ppa)
            assert serial.pop("expression_gate") == deferred.pop("expression_gate")
            assert serial["expressions"] == deferred["expressions"] == len(FIELDS)
            assert serial["groups"] == deferred["groups"]
            assert serial["max_occupied"] == 1 and deferred["max_occupied"] <= SLOTS
            assert serial["mock_gateway_calls"]["simulate_batch"] == deferred["mock_gateway_calls"]["simulate_batch"]
            output[name] = {"serial": serial, "deferred": deferred}
    print(json.dumps({"fixture": "current real domain services; synthetic ports only",
                      "field_count": len(FIELDS), "reserved_slots": SLOTS,
                      "model_delay_ms": MODEL_DELAY * 1000, "simulation_delay_ms": SIM_DELAY * 1000,
                      "results": output}, indent=2))


if __name__ == "__main__":
    main()
