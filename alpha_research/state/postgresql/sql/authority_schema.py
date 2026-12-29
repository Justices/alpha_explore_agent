"""Schema checks, serialization and DDL for the isolated authority service."""

from dataclasses import dataclass

from . import Statement
from .inventory import ENDPOINT


@dataclass(frozen=True)
class LedgerSchema:
    ddl: Statement
    tables: tuple[str, ...]
    indexes: tuple[tuple[str, str], ...] = ()


INSTALLED = Statement("""
    SELECT c.relname, c.relkind, t.relname
    FROM pg_catalog.pg_class c
    LEFT JOIN pg_catalog.pg_index i
      ON i.indexrelid=c.oid AND i.indisvalid AND i.indisready
    LEFT JOIN pg_catalog.pg_class t ON t.oid=i.indrelid AND t.relnamespace=c.relnamespace
    WHERE c.relnamespace='research_authority'::regnamespace
      AND c.relname=ANY(%s)
""")
TIMEOUT = Statement("SET LOCAL lock_timeout = '10s'")
SERIALIZE = Statement("SELECT pg_catalog.pg_advisory_xact_lock(9142601, 1)")
PIN_PATH = Statement("SET LOCAL search_path = pg_catalog, pg_temp")
TARGET = Statement("""
    SELECT encode(sha256(convert_to(jsonb_build_array('authority_v1',session_user,(
""" + ENDPOINT + """
    ))::text,'UTF8')),'hex')
    WHERE current_user=session_user AND current_setting('cluster_name')<>''
      AND NOT pg_is_in_recovery() AND current_setting('default_transaction_read_only')='off'
      AND has_database_privilege(session_user,current_database(),'CONNECT')
      AND EXISTS (SELECT FROM pg_roles WHERE rolname=session_user AND rolcanlogin)
""")
SCHEMAS = Statement("SELECT pg_catalog.to_regnamespace('ar'), pg_catalog.to_regnamespace('research_authority')")
CREATE_SCHEMA = Statement("CREATE SCHEMA research_authority")
FIRST_CONTROL = Statement("""
    INSERT INTO research_authority.research_canary_control (scope_id, state)
    VALUES ('GLOBAL', 'ARMED')
""")
SEARCH_PATH = Statement("SET LOCAL search_path = research_authority, pg_temp")
CURRENT_SCHEMA = Statement("SELECT current_schema()")


GRANTS = LedgerSchema(
    Statement("""
        CREATE TABLE IF NOT EXISTS research_grant_consumptions (
            seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            grant_id TEXT NOT NULL UNIQUE,
            approval_id TEXT NOT NULL UNIQUE,
            consumption_id TEXT NOT NULL UNIQUE,
            receipt_sha256 TEXT NOT NULL,
            receipt_json TEXT NOT NULL,
            ack_json TEXT
        );
        CREATE TABLE IF NOT EXISTS research_grant_revocations (
            grant_id TEXT PRIMARY KEY,
            recorded_at TEXT NOT NULL
        );
    """),
    ("research_grant_consumptions", "research_grant_revocations"),
)


SPEND = LedgerSchema(
    Statement("""
        CREATE TABLE IF NOT EXISTS research_model_spend_limits (
            scope_id TEXT PRIMARY KEY,
            max_model_calls INTEGER NOT NULL,
            max_usd_micros INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS research_model_spend (
            seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            grant_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            attempt_id TEXT NOT NULL UNIQUE,
            reserved_usd_micros INTEGER NOT NULL,
            settled_usd_micros INTEGER,
            status TEXT NOT NULL CHECK(status IN ('RESERVED','SETTLED','UNKNOWN'))
        );
        CREATE INDEX IF NOT EXISTS research_model_spend_grant
            ON research_model_spend(grant_id);
    """),
    ("research_model_spend_limits", "research_model_spend"),
    indexes=(("research_model_spend_grant", "research_model_spend"),),
)


MODEL_RECOVERY = LedgerSchema(
    Statement("""
        CREATE TABLE IF NOT EXISTS research_model_operations (
            attempt_id TEXT PRIMARY KEY,
            provider_operation_id TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL CHECK(source IN ('SDK_REPORTED','SIGNED_READBACK')),
            recorded_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS research_model_recovery_observations (
            seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            attempt_id TEXT NOT NULL,
            evidence_id TEXT NOT NULL UNIQUE,
            evidence_sha256 TEXT NOT NULL UNIQUE,
            evidence_json TEXT NOT NULL,
            verdict TEXT NOT NULL,
            observed_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS research_model_recovery_attempt
            ON research_model_recovery_observations(attempt_id);
    """),
    ("research_model_operations", "research_model_recovery_observations"),
    indexes=(("research_model_recovery_attempt", "research_model_recovery_observations"),),
)


CANARY = LedgerSchema(
    Statement("""
        CREATE TABLE IF NOT EXISTS research_canary_control (
            scope_id TEXT PRIMARY KEY CHECK(scope_id='GLOBAL'),
            state TEXT NOT NULL CHECK(state IN ('ARMED','STOPPED')),
            event_id TEXT,
            stopped_at TEXT
        );
        CREATE TABLE IF NOT EXISTS research_canary_stop_events (
            seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id TEXT NOT NULL UNIQUE,
            scope_id TEXT NOT NULL CHECK(scope_id='GLOBAL'),
            stopped_at TEXT NOT NULL
        );
    """),
    ("research_canary_control", "research_canary_stop_events"),
)
