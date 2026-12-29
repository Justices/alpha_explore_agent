"""Independent authority ledger statements. Always run under the dedicated database guard."""

from . import Statement


# Grant consumption and revocation
GRANT_RECEIPT = Statement("""
    SELECT receipt_sha256, receipt_json, ack_json
    FROM research_grant_consumptions
    WHERE grant_id=%s
""")
REVOKED = Statement("SELECT 1 FROM research_grant_revocations WHERE grant_id=%s")
CONSUME = Statement("""
    INSERT INTO research_grant_consumptions
        (grant_id, approval_id, consumption_id, receipt_sha256, receipt_json)
    VALUES (%s, %s, %s, %s, %s)
    RETURNING seq
""")
ACKNOWLEDGE = Statement("UPDATE research_grant_consumptions SET ack_json=%s WHERE seq=%s")
ACK = Statement("SELECT ack_json FROM research_grant_consumptions WHERE grant_id=%s")
REVOKE = Statement("""
    INSERT INTO research_grant_revocations (grant_id, recorded_at)
    VALUES (%s, %s) ON CONFLICT (grant_id) DO NOTHING
""")


# Global and per-grant model budgets
ADD_LIMIT = Statement("""
    INSERT INTO research_model_spend_limits (scope_id, max_model_calls, max_usd_micros)
    VALUES (%s, %s, %s) ON CONFLICT (scope_id) DO NOTHING
""")
LIMITS = Statement("""
    SELECT max_model_calls, max_usd_micros FROM research_model_spend_limits WHERE scope_id=%s
""")
TOTALS = Statement("""
    SELECT COUNT(*), COALESCE(SUM(reserved_usd_micros), 0)
    FROM research_model_spend WHERE grant_id=%s
""")
COMMITTED = Statement("SELECT COALESCE(SUM(reserved_usd_micros), 0) FROM research_model_spend")
RESERVE = Statement("""
    INSERT INTO research_model_spend (grant_id, task_id, attempt_id, reserved_usd_micros, status)
    VALUES (%s, %s, %s, %s, 'RESERVED')
""")
QUARANTINE = Statement("""
    UPDATE research_model_spend SET status='UNKNOWN'
    WHERE grant_id=%s AND attempt_id=%s AND status='RESERVED'
""")
QUARANTINE_TASK = Statement("""
    UPDATE research_model_spend SET status='UNKNOWN'
    WHERE grant_id=%s AND task_id=%s AND attempt_id=%s AND status='RESERVED'
""")
ATTEMPT = Statement("""
    SELECT reserved_usd_micros, status FROM research_model_spend
    WHERE grant_id=%s AND attempt_id=%s
""")
SETTLE = Statement("""
    UPDATE research_model_spend SET status='SETTLED', settled_usd_micros=%s
    WHERE grant_id=%s AND attempt_id=%s
""")
SPEND_BY_STATUS = Statement("""
    SELECT status, COUNT(*), SUM(reserved_usd_micros)
    FROM research_model_spend WHERE grant_id=%s GROUP BY status
""")


# Model recovery
TASK_ATTEMPT = Statement("""
    SELECT reserved_usd_micros, status FROM research_model_spend
    WHERE grant_id=%s AND task_id=%s AND attempt_id=%s
""")
BIND_OPERATION = Statement("""
    INSERT INTO research_model_operations (attempt_id, provider_operation_id, source, recorded_at)
    VALUES (%s, %s, %s, %s)
""")
OPERATION = Statement("""
    SELECT provider_operation_id, source FROM research_model_operations WHERE attempt_id=%s
""")
OBSERVATIONS = Statement("""
    SELECT COUNT(*), MAX(seq) FROM research_model_recovery_observations WHERE attempt_id=%s
""")
LAST_OBSERVATION = Statement("""
    SELECT evidence_sha256, verdict FROM research_model_recovery_observations WHERE seq=%s
""")
APPEND_OBSERVATION = Statement("""
    INSERT INTO research_model_recovery_observations
        (attempt_id, evidence_id, evidence_sha256, evidence_json, verdict, observed_at)
    VALUES (%s, %s, %s, %s, %s, %s)
""")


# Emergency stop and telemetry
CONTROL = Statement("""
    SELECT c.state, c.event_id, c.stopped_at FROM research_canary_control c
    WHERE c.scope_id='GLOBAL' AND (SELECT count(*) FROM research_canary_control)=1
      AND ((c.state='ARMED' AND NOT EXISTS (SELECT FROM research_canary_stop_events))
        OR (c.state='STOPPED' AND (SELECT count(*) FROM research_canary_stop_events)=1
            AND EXISTS (SELECT FROM research_canary_stop_events e WHERE e.scope_id=c.scope_id
                        AND e.event_id=c.event_id AND e.stopped_at=c.stopped_at)))
""")
STOP = Statement("""
    UPDATE research_canary_control SET state='STOPPED', event_id=%s, stopped_at=%s
    WHERE scope_id='GLOBAL' AND state='ARMED' AND event_id IS NULL AND stopped_at IS NULL
        AND NOT EXISTS (SELECT FROM research_canary_stop_events)
""")
RECORD_STOP = Statement("""
    INSERT INTO research_canary_stop_events (event_id, scope_id, stopped_at) VALUES (%s, 'GLOBAL', %s)
""")
SPEND_INSTALLED = Statement("SELECT 1 WHERE to_regclass('research_authority.research_model_spend') IS NOT NULL")
GLOBAL_SPEND = Statement("""
    SELECT status, COUNT(*), COALESCE(SUM(reserved_usd_micros), 0)
    FROM research_model_spend GROUP BY status
""")
CONSUMPTIONS = Statement("SELECT COUNT(*) FROM research_grant_consumptions")
REVOCATIONS = Statement("SELECT COUNT(*) FROM research_grant_revocations")
RECOVERIES = Statement("SELECT COUNT(*) FROM research_model_recovery_observations")
GLOBAL_LIMIT = Statement("SELECT max_usd_micros FROM research_model_spend_limits WHERE scope_id='GLOBAL'")
TABLES = Statement("SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname='research_authority'")
