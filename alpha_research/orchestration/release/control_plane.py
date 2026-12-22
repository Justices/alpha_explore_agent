from alpha_research.errors import ResearchControlError

_COMPONENTS = ("research_preparation", "model_attempt", "manifest", "grant_audit",
               "catalog_contract", "live_plan")

_KNOWN_STATUSES = {
    "research_preparation": {
        "AWAITING_RESEARCH_PREPARATION", "PREPARING",
        "BLOCKED_MANUAL_REVIEW", "RESEARCH_PREPARED_OFFLINE",
    },
    "model_attempt": {
        "NO_MODEL_ATTEMPT", "MODEL_CALL_MAY_HAVE_STARTED",
        "MODEL_MOCK_UNKNOWN", "MODEL_MOCK_COMPLETED",
        "RECONCILIATION_REQUIRED",
    },
    "manifest": {
        "AWAITING_RESEARCH_OUTPUT", "GENERATED_LOCAL_NOT_AUTHORIZED",
    },
    "grant_audit": {
        "NOT_RESERVED", "RESERVED_RESEARCH_GRANT_AUDIT_ONLY",
        "RECONCILIATION_REQUIRED",
    },
    "catalog_contract": {"CATALOG_PROTOCOL_VALIDATED_NO_LIVE_DRIVER"},
}

def _status(component, task_id, callback):
    try:
        record = callback()
        if (not isinstance(record, dict)
                or record.get("status") not in _KNOWN_STATUSES[component]
                or record.get("task_id") != task_id
                or type(record.get("schema_version")) is not int
                or record["schema_version"] != 1
                or record.get("permission_to_dispatch") is not False):
            raise ResearchControlError("research status component contract drift")
        return record["status"]
    except (ResearchControlError, OSError, ValueError, TypeError, KeyError):
        # Reporting must never "fix" evidence or silently reset a failed
        # journal. Keep the source untouched for manual investigation.
        return "RECONCILIATION_REQUIRED"
