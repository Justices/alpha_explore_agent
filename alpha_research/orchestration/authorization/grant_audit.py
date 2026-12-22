import re

_VERSION = 1

_STATUS = "RESERVED_RESEARCH_GRANT_AUDIT_ONLY"

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")

_HEX64 = re.compile(r"[0-9a-f]{64}\Z")

_ENTRY = frozenset({
    "task_id", "grant_id", "operator_approval_id",
    "receipt_sha256", "request_sha256",
    "price_evidence_sha256", "reservation_at", "status",
})

_LEDGER = frozenset({"schema_version", "by_task", "state_sha256"})
