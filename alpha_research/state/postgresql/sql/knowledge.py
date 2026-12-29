"""PostgreSQL statements for knowledge."""

from . import Statement


PUBLISH_KNOWLEDGE = Statement("SELECT ar.publish_knowledge(%s,%s,%s::uuid,%s,%s,%s) AS result")
KNOWLEDGE_HISTORY = Statement("SELECT ar.knowledge_history(%s,%s,%s,%s,%s::bigint,%s::integer) AS result")
KNOWLEDGE_SCAN = Statement("SELECT ar.knowledge_scan(%s,%s,%s::jsonb,%s,%s::integer) AS result")
