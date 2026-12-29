"""independent local-pilot emergency stop and passive telemetry.

Stop is GLOBAL, durable, latched, and never reset by an API. Monitoring
exposes no keys, prompts, receipts or provider content. No real dispatch.
"""
import secrets
from datetime import datetime, timezone

from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.authority.postgresql import authority_store


def is_armed(control):
    return (control is not None and control.state == "ARMED"
            and control.event_id is None and control.stopped_at is None)


def is_stopped(control):
    return (control is not None and control.state == "STOPPED"
            and isinstance(control.event_id, str) and bool(control.event_id)
            and isinstance(control.stopped_at, str) and bool(control.stopped_at))


def assert_research_canary_not_stopped(db):
    """Must be invoked *inside* a caller's serialized transaction."""
    if not is_armed(db.control()):
        raise ResearchControlError("research independent canary stop is not armed")


class ReferenceResearchCanaryControl:
    """Reference-only operator control; no reset, dispatch, or SDK access."""

    def __init__(self, dsn):
        self._transaction = authority_store(dsn).canary

    def initialize_schema(self):
        with self._transaction(initialize=True) as db:
            row = db.control()
            if not (is_armed(row) or is_stopped(row)):
                raise ResearchControlError("research stop initial state unavailable")

    def assert_armed(self):
        """Read-only veto; the spend service checks again atomically."""
        with self._transaction() as db:
            try:
                assert_research_canary_not_stopped(db)
            except ResearchControlError as exc:
                raise ResearchControlError("research emergency stop not armed") from exc
        return True

    def trigger_stop(self):
        """Irreversibly latch stop, globally serialized with budget writes."""
        event_id = secrets.token_hex(16)
        stopped_at = datetime.now(timezone.utc).isoformat()
        with self._transaction(write=True) as db:
            try:
                if not db.stop(event_id, stopped_at):
                    raise ResearchControlError("research canary already stopped")
            except ResearchControlError as exc:
                raise ResearchControlError(
                    "research canary stop unavailable or already latched"
                ) from exc
        return {
            "schema_version": 1, "status": "CANARY_GLOBAL_STOP_LATCHED",
            "stop_state": "STOPPED", "event_id": event_id,
            "stopped_at": stopped_at, "permission_to_dispatch": False,
            "automatic_retry_allowed": False,
        }

    def snapshot(self):
        """Passive counters + global stop. All spend is *committed reserve*."""
        with self._transaction() as db:
            try:
                control = db.control()
                if not (is_armed(control) or is_stopped(control)):
                    raise ResearchControlError("research canary control invalid")
                spend, cap = db.spend()
                grants, revocations, observations = db.counts()
            except ResearchControlError as exc:
                raise ResearchControlError(
                    "research canary telemetry unavailable") from exc
        by_state = {item.status: item.attempts for item in spend}
        committed = sum(item.reserved for item in spend)
        issues = []
        if cap is None:
            issues.append("GLOBAL_SPEND_POLICY_NOT_INITIALIZED")
        if control.state == "STOPPED":
            issues.append("GLOBAL_STOP_LATCHED")
        if by_state.get("UNKNOWN", 0):
            issues.append("UNRESOLVED_PROVIDER_ATTEMPTS")
        if cap is not None and committed * 5 >= cap * 4:
            issues.append("GLOBAL_RESERVED_BUDGET_AT_LEAST_80_PERCENT")
        return {
            "schema_version": 1,
            "status": "CANARY_LOCAL_TELEMETRY_AUDIT_ONLY",
            "stop_state": control.state,
            "stop_event_id": control.event_id,
            "stop_time": control.stopped_at,
            "consumed_grants": grants,
            "revoked_grants": revocations,
            "attempts_by_status": by_state,
            "total_attempts": sum(by_state.values()),
            "total_committed_usd_micros": committed,
            "global_cap_usd_micros": cap,
            "signed_recovery_observations": observations,
            "alerts": issues,
            "provider_invoice_independently_verified": False,
            "independent_service_identity_attested": False,
            "real_canary_authorized": False,
            "permission_to_dispatch": False,
            "automatic_retry_allowed": False,
        }
