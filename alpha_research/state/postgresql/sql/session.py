"""Session setup, research binding and account ownership."""

from . import Statement


READ = Statement("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
WRITE = Statement("SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE")
RESET = Statement("DISCARD ALL")
RESEARCH_PATH = Statement("SET LOCAL search_path = pg_catalog, ar, pg_temp")
BINDING = Statement("""
    SELECT p.project_id, a.account_id, a.source_type
    FROM ar.project p CROSS JOIN ar.platform_account a
    WHERE p.project_key=%s AND a.origin=%s
      AND a.account_namespace=%s AND a.source_type=%s
""")
FIND_PROJECT = Statement("SELECT project_id FROM ar.project WHERE project_key=%s")
FIND_ACCOUNT = Statement("""
    SELECT account_id FROM ar.platform_account WHERE origin=%s AND account_namespace=%s AND source_type=%s
""")
RULES = Statement("""
    SELECT e.owner_id,e.usage_key,e.saved_at,e.evidence_id,b.body FROM ar.research_evidence e
        JOIN ar.evidence_blob b USING(account_id,blob_ref,bytes_sha)
    WHERE e.project_id=%s AND e.kind=%s AND e.owner_kind=%s
""")
LOCK_KEY = Statement("SELECT hashtextextended(%s::text,0) AS key")
TRY_LOCK = Statement("SELECT pg_try_advisory_lock(%s::bigint) AS ok")
UNLOCK = Statement("SELECT pg_advisory_unlock(%s::bigint) AS ok")
HOLDS_LOCK = Statement("""
    SELECT EXISTS (
        SELECT FROM pg_catalog.pg_locks
        WHERE locktype='advisory' AND pid=pg_backend_pid() AND granted
          AND objsubid=1 AND mode='ExclusiveLock'
          AND classid::bigint=(%s::bigint >> 32 & 4294967295)
          AND objid::bigint=(%s::bigint & 4294967295)
    ) AS ok
""")
