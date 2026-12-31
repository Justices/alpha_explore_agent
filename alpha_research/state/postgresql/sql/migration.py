"""Read-only migration statements. Project scope is checked before any body scan."""

import re
from . import Statement


CHECKPOINT = Statement("""
    SELECT pg_current_snapshot()::text,clock_timestamp(),current_setting('server_version_num'),
           datcollate,datctype,datlocprovider,datcollversion,pg_database_collation_actual_version(oid),
           current_setting('server_encoding'),pg_is_in_recovery()
    FROM pg_database WHERE datname=current_database()
""")
PROJECTS = Statement("SELECT project_id,project_key FROM ar.project ORDER BY project_id")
SERVICE_ACCESS = Statement("""
    SELECT r.rolname::text,r.rolcanlogin,r.rolsuper,r.rolcreatedb,r.rolcreaterole,r.rolbypassrls,
           r.rolreplication,EXISTS(SELECT FROM pg_auth_members WHERE member=r.oid)
    FROM pg_roles r WHERE r.rolname=ANY(%s) ORDER BY r.rolname COLLATE "C"
""")
EXPORTED = Statement("SELECT pg_export_snapshot()")
COLUMNS = Statement("""
    SELECT r.relname,a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull,
           pg_get_expr(d.adbin,d.adrelid),a.attgenerated,a.attidentity,
           array_position(k.conkey,a.attnum),a.attnum
    FROM pg_class r JOIN pg_attribute a ON a.attrelid=r.oid
    LEFT JOIN pg_attrdef d ON d.adrelid=r.oid AND d.adnum=a.attnum
    LEFT JOIN pg_constraint k ON k.conrelid=r.oid AND k.contype='p'
    WHERE r.relnamespace='ar'::regnamespace AND r.relkind IN ('r','p')
      AND a.attnum>0 AND NOT a.attisdropped
    ORDER BY r.relname COLLATE "C",a.attname COLLATE "C"
""")


def rows(table, columns, keys):
    """Only real, previously inventoried lower-case identifiers are permitted."""
    for field in (table, *columns, *keys):
        if not re.fullmatch("[a-z_][a-z0-9_]*", field):
            raise ValueError("Unexpected migration identifier")
    if not keys or not set(keys) <= set(columns):
        raise ValueError("Missing migration key")
    primary = ",".join(f'"{key}"::text' for key in keys)
    values = ",".join(f'"{column}"::text' for column in columns)
    order = ",".join(f'"{key}"::text COLLATE "C"' for key in keys)
    return Statement(f'SELECT ARRAY[{primary}],ARRAY[{values}] FROM ar."{table}" ORDER BY {order}')


# Metadata only. The reference traversal never needs bodies or private task inputs.
MEMBERSHIP = Statement("""
    SELECT account_id, project_id FROM ar.research_task
    UNION SELECT account_id, project_id FROM ar.research_evidence
    UNION SELECT account_id, project_id FROM ar.research_run
""")

PROBES = Statement("""
    SELECT o.observation_id,o.reused_id,o.plan_id,o.pool_id,o.proof_id,e.project_id
    FROM ar.probe_observation o JOIN ar.research_evidence e
        ON e.account_id=o.account_id AND e.evidence_id=o.plan_id
    WHERE o.account_id=%s
""")
PROFILES = Statement("""
    SELECT d.profile_id,d.key_sha,d.rebound_from,d.source_id,d.body_id,e.project_id
    FROM ar.data_profile d JOIN ar.research_evidence e
        ON e.account_id=d.account_id AND e.evidence_id=d.body_id
    WHERE d.account_id=%s
""")
CONSUMPTION = Statement("""
    SELECT r.project_id,t.relation_id,t.profile_id,t.consumption_input_id
    FROM ar.profile_relation t JOIN ar.research_run r USING(account_id,research_id)
    WHERE t.account_id=%s AND t.relation='consumed_by'
""")
OPEN_LAUNCHES = Statement("""
    SELECT t.project_id,l.launch_id,l.manifest_id
    FROM ar.task_execution l JOIN ar.research_task t USING(account_id,task_id)
    WHERE l.account_id=%s AND l.closed_at IS NULL
""")
OPEN_CALLS = Statement("""
    SELECT r.project_id,c.call_id,c.context_id,c.audit_id
    FROM ar.model_call c JOIN ar.research_run r USING(account_id,research_id)
    WHERE c.account_id=%s AND c.settled_at IS NULL
""")
OPEN_ATTEMPTS = Statement("""
    SELECT t.project_id,p.attempt_id,p.platform_request_id,p.admission_id,p.marker_id
    FROM ar.submission_attempt p JOIN ar.research_task t USING(account_id,task_id)
    WHERE p.account_id=%s AND p.settled_at IS NULL
""")
HELD_KEYS = Statement("""
    SELECT r.project_id,x.key_sha,i.inputs_id
    FROM ar.research_expression x JOIN ar.simulation_intent i USING(account_id,unit_id,research_id)
    JOIN ar.research_run r USING(account_id,research_id)
    WHERE x.account_id=%s AND x.key_held
""")
HISTORY = Statement("""
    SELECT e.project_id,h.domain_key,h.contract,h.fingerprint,h.source_id
    FROM ar.backtest_fingerprint h JOIN ar.research_evidence e
        ON e.account_id=h.account_id AND e.evidence_id=h.source_id
    WHERE h.account_id=%s
""")
