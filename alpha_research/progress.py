"""Optional launch progress for the Workbench. Callers supply safe text only."""

from datetime import datetime
import json
import os
import math
from threading import Lock
from pathlib import Path
from contextlib import contextmanager
from contextvars import ContextVar

from alpha_research.observability import get_logger, redact_text, failure_detail

logger = get_logger(__name__)


PROGRESS_ENV = "ALPHA_RESEARCH_PROGRESS_FILE"
_progress_path = ContextVar("research_progress_path", default=None)
_progress_write_lock = Lock()
_PIPELINE_PHASES = frozenset({
    "structure_ready", "packet_reviewed", "slot_ready", "first_dispatch",
    "readback_ready", "simulation_posting", "simulation_dispatch_ack",
    "simulation_response_received", "simulation_readback_verified",
    "qualification_completed", "qualification_io_ready", "model_completed", "model_failed",
    "pipeline_mode", "groups_published", "queue_backpressure", "feedback_frozen",
    "simulation_outcome_unknown", "batch_qualified", "attribution_completed",
    "attribution_pending", "qualification_evidence_collected", "semantic_profile_cache",
    "semantic_parallel", "semantic_dataset_cache", "semantic_field_cache", "semantic_packet_cache", "relationship_graph_cache", "slot_capacity_sample",
    "slot_blocked_interval", "field_diagnostics_cache",
})
_PIPELINE_METRICS = frozenset({
    "packets", "workers", "elapsed_ms", "wait_ms", "fields", "accepted", "rejected",
    "selected_anchors", "unselected_anchors", "admitted_families",
    "admitted_expressions", "rejected_families",
    "expressions", "groups", "queued", "in_flight", "task_reserved",
    "account_pending", "task_pending", "available", "token_in", "token_out",
    "candidate_count", "preferred_count", "pending_count",
    "readback_delay_ms", "intent_wait_ms", "response_wait_ms", "queue_capacity",
    "deferred", "cache_hits", "cache_misses", "saved_reuses", "feedback_rows",
    "mechanism_observations", "manifest_bytes", "group_bytes", "write_files",
    "generation_complete", "task_receipt_recorded", "task_unconfirmed",
    "ready_head", "profile_cache_hits", "diagnostic_probes", "diagnostic_skipped", "catalog_only", "cached_input_tokens", "uncached_input_tokens", "prompt_bytes",
})


@contextmanager
def progress_destination(path):
    token = _progress_path.set(path)
    try:
        yield
    finally:
        _progress_path.reset(token)


def pipeline_stage(*, phase, metrics=None, workflow=None):
    """Validate an advisory stage projection; never supplies admission evidence."""
    safe = {}
    for name, value in (metrics if isinstance(metrics, dict) else {}).items():
        if name in _PIPELINE_METRICS and (type(value) is int and abs(value) < 10**18 or type(value) is float and math.isfinite(value)):
            safe[name] = value
    stage = {"phase": phase, "metrics": safe} if isinstance(phase, str) and phase in _PIPELINE_PHASES else {}
    if isinstance(workflow, str) and workflow in {"regular", "diagnostic", "super", "optimization", "optimization_regular", "optimization_super", "ppa"}:
        stage["workflow"] = workflow
    return stage


def elapsed_since_intent_state(record, status, *, now=None):
    """Advisory wall-clock delta, including recovery/downtime, not HTTP latency."""
    try:
        stamp = next(row["at"] for row in reversed(record.get("history", []))
                     if row["status"] == status)
        start = datetime.fromisoformat(stamp)
        end = now if now is not None else datetime.now().astimezone()
        if start.tzinfo is None or end.tzinfo is None:
            return None
        delta = (end - start).total_seconds() * 1000
        return round(delta, 3) if math.isfinite(delta) and delta >= 0 else None
    except (AttributeError, KeyError, TypeError, ValueError, StopIteration, OverflowError):
        return None


def saved_readback_delay(batch_dir):
    """Best-effort telemetry; never verifies or grants qualification."""
    return intent_readback_delay(Path(batch_dir) / "simulation_intent.json")


def intent_readback_delay(path):
    try:
        path = Path(path)
        if any(part.is_symlink() for part in (path, *path.parents)):
            return None
        record = json.loads(path.read_text(encoding="utf-8"))
        return (elapsed_since_intent_state(record, "READ_BACK")
                if record.get("status") == "READ_BACK" else None)
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def write_pipeline_progress(message, *, phase, metrics=None, workflow=None):
    _write_progress(message, stage=pipeline_stage(phase=phase, metrics=metrics, workflow=workflow))


def write_progress(message, path=None):
    _write_progress(message, path=path)


def _write_progress(message, path=None, *, stage=None):
    message = redact_text(message)
    if stage:
        logger.info("%s pipeline=%s", message, json.dumps(stage, ensure_ascii=True, sort_keys=True))
    else:
        logger.info("%s", message)
    path = path or _progress_path.get() or os.environ.get(PROGRESS_ENV)
    if not path:
        return
    event = {"time": datetime.now().astimezone().isoformat(timespec="milliseconds"),
             "message": message, **(stage or {})}
    try:
        with _progress_write_lock, Path(path).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError as exc:
        # An unavailable log must never change a platform operation's outcome.
        logger.warning("进度事件文件不可写 error=%s", failure_detail(exc))
