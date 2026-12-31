"""Bounded raw scans used to verify source bytes before projecting business state."""

from . import Statement


BLOBS = Statement("SELECT bytes_sha, byte_count, body FROM ar.evidence_blob")
MANUALS = Statement("SELECT manual_etag, manual_bytes FROM ar.project")
FIELD_RAW = Statement("SELECT fields_sha, fields_bytes FROM ar.platform_dataset WHERE fields_bytes IS NOT NULL")

# Do not retrieve unselected catalog bodies for every metadata row.
CATALOGS = Statement("""
    SELECT e.account_id,e.evidence_id,e.kind,e.selection_mode,e.source_count,e.source_sha,b.body,src.body
    FROM ar.research_evidence e
    JOIN ar.evidence_blob b USING(account_id,retention_key,bytes_sha)
    LEFT JOIN ar.evidence_blob src ON src.account_id=e.account_id AND src.retention_key=e.retention_key
        AND src.bytes_sha=e.source_sha AND e.selection_mode='SELECTED'
    WHERE e.selection_mode IN ('SELECTED','FULL')
    ORDER BY e.account_id,e.evidence_id
""")

MISSING_ORIGINALS = Statement("""
    SELECT e.account_id, e.evidence_id
    FROM ar.research_evidence e
    LEFT JOIN ar.evidence_blob b USING(account_id,retention_key,bytes_sha)
    LEFT JOIN ar.research_evidence p ON p.account_id=e.account_id AND p.project_id=e.project_id
        AND p.evidence_id=e.parent_id
    WHERE b.bytes_sha IS NULL OR (e.parent_id IS NOT NULL AND p.evidence_id IS NULL)
""")
