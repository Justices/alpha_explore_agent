"""Advisory wall-clock integrals of retained local submission markers.

This is not remote execution time, and not a capacity/admission authority.
Each retained POST marker represents one locally held batch slot.
"""
from datetime import datetime, timezone

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.evidence import simulation_path
from alpha_research.integrations.brain.runtime.terminal_capacity import terminal_failure_evidence


def _time(value):
    if not isinstance(value, str):
        raise ValueError("missing observation timestamp")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("observation timestamp must include an offset")
    return result


def _attempt_intervals(path, marker, progress, now):
    if not isinstance(progress, dict):
        raise ValueError("missing progress")
    for key in ("submission_attempt_id", "request_sha256", "receipt_sha256"):
        value = marker.get(key)
        if not isinstance(value, str) or not value or progress.get(key) != value:
            raise ValueError("attempt identity mismatch")
    start = _time(marker.get("post_started_at"))
    ready = _time(marker.get("admission_ready_at"))
    status = progress.get("status")
    if status not in {"SUBMITTING", "SUBMITTED", "COMPLETE", "STOPPED_BEFORE_SUBMISSION"}:
        raise ValueError("unrecognized occupancy state")
    if status == "COMPLETE":
        end = _time(progress.get("capacity_completed_at"))
        pending = False
    elif (proof := terminal_failure_evidence(path, marker, progress)) is not None:
        if not proof.get("evidence_sha256") or proof["evidence_sha256"] != progress.get("terminal_capacity_evidence_sha256"):
            raise ValueError("terminal observation timestamp lacks its evidence binding")
        end = _time(progress.get("terminal_capacity_observed_at"))
        pending = False
    else:
        end = now
        pending = True
    if status in {"COMPLETE", "SUBMITTED"}:
        simulation_path(progress.get("resume_url"))
        receipt = _time(progress.get("receipt_recorded_at"))
    else:
        if progress.get("receipt_recorded_at") is not None or progress.get("resume_url"):
            raise ValueError("receipt conflicts with submission state")
        receipt = end
    if not ready <= start <= receipt <= end <= now:
        raise ValueError("out-of-order observation timestamps")
    return {
        "pending": pending,
        "marker_slot_ms": (end - start).total_seconds() * 1000,
        "unconfirmed_receipt_slot_ms": (receipt - start).total_seconds() * 1000,
        "recorded_receipt_slot_ms": (end - receipt).total_seconds() * 1000,
        "admission_to_marker_ms": (start - ready).total_seconds() * 1000,
    }


def retained_occupancy_timing(ledger, account, task_id, *, now=None):
    """Aggregate exact task/account retained attempts, without modifying files.

    Older or malformed records have unknown timing. Proven-unsubmitted
    attempts whose markers were removed, deleted task records, and time
    before admission are outside this retained-marker measurement.
    """
    now = now if now is not None else datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("observation clock must include an offset")
    if not isinstance(account, str) or not account or not task_id:
        return None
    totals = {name: 0.0 for name in ("marker_slot_ms", "unconfirmed_receipt_slot_ms",
                                  "recorded_receipt_slot_ms", "admission_to_marker_ms")}
    retained = measured = pending_measured = 0
    try:
        for path, marker, progress in ledger.records(account):
            # Legacy account-less markers still block capacity through the
            # original ledger; they cannot establish account attribution here.
            if marker.get("account_namespace") != account:
                continue
            if ledger.owner(path, marker) != task_id:
                continue
            retained += 1
            try:
                row = _attempt_intervals(path, marker, progress, now)
            except (OSError, ValueError, TypeError, OverflowError, PlatformError):
                continue
            measured += 1
            pending_measured += int(row["pending"])
            for key in totals:
                totals[key] += row[key]
    except (OSError, ValueError, TypeError, KeyError, PlatformError):
        # A partial scan cannot be reported as a complete retained population.
        return None
    return {"scope": "retained_local_markers_only",
            "observed_at": now.isoformat(), "retained_attempts": retained,
            "measured_attempts": measured, "unmeasured_attempts": retained - measured,
            "measured_pending_attempts": pending_measured,
            **{key: round(value, 3) if measured else None for key, value in totals.items()}}
