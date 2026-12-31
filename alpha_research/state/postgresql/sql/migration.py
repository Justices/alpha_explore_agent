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
ACCOUNTS = Statement("SELECT account_id, reconciled, stop_requested FROM ar.platform_account ORDER BY account_id")
PARENTS = Statement("""
    SELECT dataset_key,name,category_id,category_name,subcategory_id,subcategory_name,fields_parent_sha
    FROM ar.platform_dataset
""")
LAUNCHES_BY_STATUS = Statement("""
    SELECT l.account_id,t.project_id,l.task_id,l.launch_id
    FROM ar.task_execution l JOIN ar.research_task t USING(account_id,task_id)
    WHERE l.status=%s ORDER BY l.account_id,l.created_at,l.task_id COLLATE "C"
""")

# Scan ownership links independently of the original bytes so a missing blob cannot drop a row.
EVIDENCE_REFERENCES = Statement("""
    SELECT b.bytes_sha, e.parent_id, p.evidence_id
    FROM ar.research_evidence e
    LEFT JOIN ar.evidence_blob b USING(account_id,retention_key,bytes_sha)
    LEFT JOIN ar.research_evidence p ON p.account_id=e.account_id AND p.project_id=e.project_id
        AND p.evidence_id=e.parent_id
""")
BLOBS = Statement("SELECT bytes_sha, byte_count, body FROM ar.evidence_blob")
MANUALS = Statement("SELECT manual_etag, manual_bytes FROM ar.project")
FIELD_RAW = Statement("SELECT fields_sha, fields_bytes FROM ar.platform_dataset WHERE fields_bytes IS NOT NULL")

# Fetch a second body only for selection modes requiring separate source bytes.
CATALOGS = Statement("""
    SELECT e.account_id,e.evidence_id,e.kind,e.selection_mode,e.source_count,e.source_sha,b.body,src.body
    FROM ar.research_evidence e
    JOIN ar.evidence_blob b USING(account_id,retention_key,bytes_sha)
    LEFT JOIN ar.evidence_blob src ON src.account_id=e.account_id AND src.retention_key=e.retention_key
        AND src.bytes_sha=e.source_sha AND e.selection_mode=%s
    WHERE e.selection_mode=ANY(%s)
    ORDER BY e.account_id,e.evidence_id
""")
