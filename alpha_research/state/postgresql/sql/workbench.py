"""PostgreSQL statements for workbench."""

from . import Statement


READ_MANUAL_RECORDS = Statement(
    "SELECT manual_bytes AS body,manual_etag AS digest FROM ar.read_manual_records(%s)"
)
REPLACE_MANUAL_RECORDS = Statement("SELECT ar.replace_manual_records(%s,%s::ar.digest_hex,%s) AS digest")
EXPORT_RECORD = Statement("SELECT body,bytes_sha AS digest FROM ar.export_record(%s,%s,%s)")
REMOVE_TASK = Statement("SELECT ar.remove_task(%s,%s,%s::jsonb) AS result")
CLEANUP_TASK = Statement("SELECT ar.cleanup_task(%s,%s,%s,%s::uuid,%s) AS result")
