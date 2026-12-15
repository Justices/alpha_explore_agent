"""Bounded read-only progress projection."""

import json
import os
import math

from alpha_research.progress import pipeline_stage
from alpha_research.state.trusted_evidence import open_trusted_evidence


def recent_progress(path):
    try:
        with open_trusted_evidence(path, label="launch progress log") as stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - 65536))
            lines = stream.read(65536).splitlines()
    except (OSError, RuntimeError):
        return []
    events = []
    for line in lines[-60:]:
        try:
            event = json.loads(line)
        except (UnicodeError, ValueError):
            continue
        if (
            isinstance(event, dict)
            and isinstance(event.get("time"), str)
            and isinstance(event.get("message"), str)
        ):
            events.append(event)
    return events


def latest_pipeline_stages(events):
    """Latest observed stage records in the bounded launch-log window."""
    stages = {}
    for event in events:
        stage = pipeline_stage(phase=event.get("phase"), metrics=event.get("metrics"),
                               workflow=event.get("workflow"))
        if "phase" in stage:
            stages[stage["phase"]] = {"time": event["time"], **stage}
    return stages


def sampled_slot_metrics(phases):
    """Point observations and left-endpoint estimates over explicit blocked waits.

    Not a continuous integral: omit missing diagnostics, unobserved periods
    and collector-full waits. The head has passed the local group budget
    check, not all final simulation admission checks.
    """
    samples = phases.get("slot_capacity_sample", [])
    waits = phases.get("slot_blocked_interval", [])

    def valid_count(value):
        return type(value) is int and 0 <= value <= 8

    def valid_partition(row):
        return (all(valid_count(row.get(key)) for key in (
                    "task_pending", "task_receipt_recorded", "task_unconfirmed"))
                and row["task_pending"] == row["task_receipt_recorded"] + row["task_unconfirmed"])

    def valid_wait(row):
        value = row.get("wait_ms")
        return (row.get("available") == 0 and type(value) in (int, float)
                and math.isfinite(value) and 0 <= value < 10**18)

    known = [row for row in waits if valid_wait(row) and valid_partition(row)]
    blocked = [row for row in waits if valid_wait(row)]
    heads = [row for row in samples if row.get("ready_head") == 1
             and valid_count(row.get("available"))]
    return {
        "scope": "observed_blocked_waits_only",
        "samples": len(samples),
        "samples_with_partition": sum(valid_partition(row) for row in samples),
        "ready_head_available_samples": sum(row["available"] > 0 for row in heads),
        "ready_head_blocked_samples": sum(row["available"] == 0 for row in heads),
        "blocked_intervals": len(blocked),
        "classified_intervals": len(known),
        "blocked_wait_ms": round(sum(row["wait_ms"] for row in blocked), 3),
        "ready_head_blocked_wait_ms": round(sum(row["wait_ms"] for row in blocked
                                               if row.get("ready_head") == 1), 3),
        "classified_wait_ms": round(sum(row["wait_ms"] for row in known), 3),
        "estimated_unconfirmed_slot_ms": round(sum(row["wait_ms"] * row["task_unconfirmed"]
                                                   for row in known), 3) if known else None,
        "estimated_receipt_recorded_slot_ms": round(sum(row["wait_ms"] * row["task_receipt_recorded"]
                                                       for row in known), 3) if known else None,
    }


def observed_pipeline_metrics(events):
    """Recent launch-log sample, never lifetime counters or admission evidence.

    Counts are occurrences of structured observations; recoveries and re-audits
    may repeat events. Missing provider usage stays unknown instead of zero.
    """
    rows = []
    for event in events:
        if not isinstance(event, dict):
            continue
        stage = pipeline_stage(phase=event.get("phase"), metrics=event.get("metrics"),
                               workflow=event.get("workflow"))
        if "phase" in stage:
            rows.append(stage)
    def nonnegative(value):
        return type(value) in (int, float) and 0 <= value < 10**18
    def distribution(samples):
        ordered = sorted(samples)
        if not ordered:
            return None
        return {"samples": len(ordered),
                "p50_ms": ordered[math.ceil(len(ordered) * .5) - 1],
                "p95_ms": ordered[math.ceil(len(ordered) * .95) - 1]}
    phases = {}
    workflows = {}
    for row in rows:
        phases.setdefault(row["phase"], []).append(row["metrics"])
        if "workflow" in row:
            counts = workflows.setdefault(row["workflow"], {})
            counts[row["phase"]] = counts.get(row["phase"], 0) + 1
    models = phases.get("model_completed", []) + phases.get("model_failed", [])
    usage_known = [m for m in models if all(nonnegative(m.get(key)) for key in ("token_in", "token_out"))]
    cache = {}
    for name in ("semantic_profile_cache", "semantic_dataset_cache", "semantic_field_cache", "semantic_packet_cache", "relationship_graph_cache", "field_diagnostics_cache"):
        items = phases.get(name, [])
        if items:
            cache[name] = {key: sum(m[key] for m in items if nonnegative(m.get(key)))
                           for key in ("cache_hits", "cache_misses", "saved_reuses")}
    cache_usage = [m for m in models if all(type(m.get(k)) is int and nonnegative(m[k]) for k in
                   ("token_in", "cached_input_tokens", "uncached_input_tokens"))
                   and m["cached_input_tokens"] + m["uncached_input_tokens"] == m["token_in"]]
    total_cache_input = sum(m["token_in"] for m in cache_usage)
    cached = sum(m["cached_input_tokens"] for m in cache_usage)
    diagnostics = phases.get("field_diagnostics_cache", [])
    latest_diagnostics = diagnostics[-1] if diagnostics else None
    durations = {}
    for phase, items in phases.items():
        for key in ("elapsed_ms", "wait_ms", "readback_delay_ms", "intent_wait_ms", "response_wait_ms"):
            sample = distribution([m[key] for m in items if nonnegative(m.get(key))])
            if sample:
                durations[phase + "." + key] = sample
    return {"scope": "recent_launch_log_window", "observations": len(rows),
            "phase_counts": {phase: len(items) for phase, items in phases.items()},
            "workflow_phase_counts": workflows,
            "model": {"returned": len(phases.get("model_completed", [])),
                      "failed": len(phases.get("model_failed", [])),
                      "usage_known": len(usage_known), "usage_unknown": len(models) - len(usage_known),
                      "token_in": sum(m["token_in"] for m in usage_known) if usage_known else None,
                      "token_out": sum(m["token_out"] for m in usage_known) if usage_known else None},
            "model_cache": {"known": len(cache_usage), "unknown": len(models) - len(cache_usage),
                            "cached_input_tokens": cached if cache_usage else None,
                            "uncached_input_tokens": total_cache_input - cached if cache_usage else None,
                            "hit_rate": cached / total_cache_input if total_cache_input else None},
            "field_diagnostics": latest_diagnostics,
            "cache": cache, "durations": durations,
            "capacity": sampled_slot_metrics(phases)}
