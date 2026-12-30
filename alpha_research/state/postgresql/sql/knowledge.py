"""PostgreSQL statements for knowledge."""

from . import Statement


PUBLISH_KNOWLEDGE = Statement("SELECT ar.publish_knowledge(%s,%s,%s::uuid,%s,%s,%s) AS result")
KNOWLEDGE_HISTORY = Statement("SELECT ar.knowledge_history(%s,%s,%s,%s,%s::bigint,%s::integer) AS result")
KNOWLEDGE_SCAN = Statement("SELECT ar.knowledge_scan(%s,%s,%s::jsonb,%s,%s::integer) AS result")
FIELD_PROFILE_SOURCES = Statement("""
    WITH profiles AS MATERIALIZED (
        SELECT key_sha, ar.profile_record(%s,%s,key_sha,NULL) AS doc
        FROM unnest(%s::text[]) AS requested(key_sha)
    )
    SELECT coalesce(jsonb_object_agg(key_sha,doc #> '{record,evidence}'),'{}'::jsonb) AS result
    FROM profiles WHERE doc->>'status'='AVAILABLE' AND doc->>'reason' IS NULL
""")
