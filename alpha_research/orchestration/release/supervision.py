"""offline Canary supervision, evidence freshness and stop decision.

This pure decision engine never invokes a real Provider, BRAIN, or the
irreversible admin Stop endpoint. A separately authorized operator operates
the existing independent Stop; absence of telemetry is NOT permission.
"""
from datetime import datetime, timezone

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.release.canary import _check_monitor
from alpha_research.orchestration.release.contracts import BILLING_STATUSES
from alpha_research.orchestration.release.contracts import BRAIN_STATUSES
from alpha_research.orchestration.release.contracts import canary_status
from alpha_research.state.fingerprint import fingerprint_json

_MONOTONIC = ("consumed_grants", "revoked_grants", "total_attempts",
              "total_committed_usd_micros", "signed_recovery_observations")


def _timestamp(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ResearchControlError("Canary observation time invalid") from exc
    else:
        raise ResearchControlError("Canary observation time missing")
    if result.tzinfo is None or result.utcoffset() is None:
        raise ResearchControlError("Canary observation must be timezone aware")
    return result.astimezone(timezone.utc)


def inspect_canary_supervision(*, task_id, monitor=None, observed_at=None,
                                  previous_monitor=None,
                                  previous_observed_at=None,
                                  billing_report=None, brain_report=None,
                                  now=None, max_age_seconds=90):
    """Evaluate a bounded telemetry snapshot and independent evidence chain.

    A missing/stale monitor, Stop latch, any alerts, an UNKNOWN attempt,
    budget pressure or mismatched billing is a fail-closed incident signal.
    A prior snapshot detects counter rollback and Stop resurrection. Neither
    an ARMED local monitor nor untrusted invoice validates a real Canary.
    """
    if not isinstance(task_id, str) or not task_id.strip():
        raise ResearchControlError("Canary Task ID invalid")
    if type(max_age_seconds) is not int or not 1 <= max_age_seconds <= 3600:
        raise ResearchControlError("Canary heartbeat bound invalid")
    current_time = _timestamp(now) if now is not None else datetime.now(timezone.utc)
    if (previous_monitor is None) != (previous_observed_at is None):
        raise ResearchControlError("Canary previous snapshot must be paired")
    if monitor is None and (observed_at is not None or previous_monitor is not None):
        raise ResearchControlError("Canary monitoring evidence incomplete")
    reasons = set()
    age = None
    age_us = None
    stop_latched = False
    stop_state = "UNKNOWN"
    digest = None
    if monitor is None:
        reasons.add("RELEASE_MONITOR_MISSING")
    else:
        _check_monitor(monitor)
        if observed_at is None:
            raise ResearchControlError("Canary observation timestamp required")
        timestamp = _timestamp(observed_at)
        delta = current_time - timestamp
        age_us = (delta.days * 86_400_000_000
                  + delta.seconds * 1_000_000 + delta.microseconds)
        if age_us < -5_000_000:
            raise ResearchControlError("Canary monitor timestamp in future")
        if age_us > max_age_seconds * 1_000_000:
            reasons.add("RELEASE_MONITOR_STALE")
        age = (abs(age_us) // 1_000_000) * (1 if age_us >= 0 else -1)
        digest = fingerprint_json(monitor)
        stop_state = monitor["stop_state"]
        stop_latched = stop_state == "STOPPED"
        if stop_latched:
            reasons.add("RELEASE_GLOBAL_STOP_LATCHED")
        if monitor["attempts_by_status"].get("UNKNOWN", 0) > 0:
            reasons.add("RELEASE_UNKNOWN_PROVIDER_OUTCOME")
        if monitor["global_cap_usd_micros"] is None:
            reasons.add("RELEASE_GLOBAL_SPEND_CAP_MISSING")
        if monitor["global_cap_usd_micros"] is not None:
            if 5 * monitor["total_committed_usd_micros"] >= (
                    4 * monitor["global_cap_usd_micros"]):
                reasons.add("RELEASE_GLOBAL_BUDGET_PRESSURE")
        for alert in monitor["alerts"]:
            reasons.add("RELEASE_MONITOR_ALERT_" + alert)
        if previous_monitor is not None:
            _check_monitor(previous_monitor)
            previous_time = _timestamp(previous_observed_at)
            if previous_time >= timestamp:
                raise ResearchControlError("Canary monitoring time regressed")
            if any(monitor[key] < previous_monitor[key] for key in _MONOTONIC):
                reasons.add("RELEASE_COUNTER_REGRESSION")
            old_cap = previous_monitor["global_cap_usd_micros"]
            new_cap = monitor["global_cap_usd_micros"]
            if old_cap is not None and old_cap != new_cap:
                reasons.add("RELEASE_SPEND_POLICY_MUTATED")
            if previous_monitor["stop_state"] == "STOPPED":
                if (monitor["stop_state"] != "STOPPED"
                        or monitor["stop_event_id"] != previous_monitor["stop_event_id"]
                        or monitor["stop_time"] != previous_monitor["stop_time"]):
                    reasons.add("RELEASE_STOP_LATCH_REGRESSION")
    if billing_report is not None:
        if (not isinstance(billing_report, dict)
                or billing_report.get("task_id") != task_id
                or not isinstance(billing_report.get("status"), str)
                or billing_report["status"] not in BILLING_STATUSES
                or billing_report.get("permission_to_dispatch") is not False
                or billing_report.get("provider_invoice_independently_verified") is not False):
            raise ResearchControlError("Canary billing evidence invalid")
        if billing_report["status"] == "RELEASE_RECONCILIATION_REQUIRED":
            reasons.add("RELEASE_BILLING_RECONCILIATION_REQUIRED")
    if brain_report is not None:
        if (not isinstance(brain_report, dict)
                or brain_report.get("task_id") != task_id
                or not isinstance(brain_report.get("status"), str)
                or brain_report["status"] not in BRAIN_STATUSES
                or brain_report.get("permission_to_dispatch") is not False
                or brain_report.get("brain_read_invoked") is not False
                or brain_report.get("platform_session_independently_authenticated") is not False):
            raise ResearchControlError("Canary BRAIN read evidence invalid")
        if brain_report["status"] != "RELEASE_BRAIN_READ_FRAME_AUDITED_NO_LIVE":
            reasons.add("RELEASE_BRAIN_SESSION_NOT_ADMITTED")
        elif monitor is not None and brain_report["authority_stop_state"] != stop_state:
            reasons.add("RELEASE_BRAIN_MONITOR_STOP_DRIFT")
    # Every incident is a stop/veto recommendation, never an autonomous
    # irreversible administrative action or a live-dispatch capability.
    stop_required = bool(reasons)
    status = canary_status(stop_latched, stop_required)
    return {
        "schema_version": 1, "task_id": task_id, "status": status,
        "monitor_sha256": digest,
        "monitor_age_seconds": age,
        "monitor_age_microseconds": age_us,
        "heartbeat_limit_seconds": max_age_seconds,
        "stop_state": stop_state, "stop_latched": stop_latched,
        "stop_required": stop_required,
        "reasons": sorted(reasons),
        "billing_report_sha256": (fingerprint_json(billing_report)
                                  if billing_report is not None else None),
        "brain_report_sha256": (fingerprint_json(brain_report)
                                if brain_report is not None else None),
        "operator_admin_stop_required": stop_required and not stop_latched,
        "admin_stop_invoked": False, "watchdog_executed": False,
        "independent_canary_attested": False,
        "live_canary_authorized": False,
        "model_call_authorized": False,
        "brain_read_authorized": False,
        "brain_simulation_authorized": False,
        "alpha_submission_authorized": False,
        "automatic_retry_allowed": False,
        "permission_to_dispatch": False,
    }
