"""Session setup, research binding and account ownership."""

from . import Statement


READ = Statement("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
WRITE = Statement("SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE")
RESET = Statement("DISCARD ALL")
RESEARCH_PATH = Statement("SET LOCAL search_path = pg_catalog, ar, pg_temp")
UTC = Statement("SET LOCAL TIME ZONE 'UTC'")
BINDING = Statement("""
    SELECT p.project_id, a.account_id, a.source_type
    FROM ar.project p CROSS JOIN ar.platform_account a
    WHERE p.project_key=%s AND a.origin=%s
      AND a.account_namespace=%s AND a.source_type=%s
      AND (position('/brain/' in p.project_key)=0
           OR (a.source_type='LIVE' AND a.origin='https://api.worldquantbrain.com'
               AND split_part(p.project_key,'/brain/',2)=a.account_namespace))
""")
FIND_PROJECT = Statement("SELECT project_id FROM ar.project WHERE project_key=%s")
FIND_ACCOUNT = Statement("""
    SELECT account_id FROM ar.platform_account WHERE origin=%s AND account_namespace=%s AND source_type=%s
""")
RULES = Statement("""
    SELECT e.owner_id,e.usage_key,b.body FROM ar.research_evidence e
        JOIN ar.evidence_payload b USING(account_id,evidence_id,bytes_sha)
    WHERE e.project_id=%s AND e.kind='project_rule' AND e.owner_kind='project_rule'
    ORDER BY e.saved_at DESC,e.evidence_id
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
TARGET = Statement("""
    SELECT current_user=session_user AND ar_deploy.accepted(%s::uuid, %s::text, %s::integer, true) AS ok
""")
