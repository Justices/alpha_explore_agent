from alpha_research.application.task_maintenance import local_deletion_allowed

ACTIVE = {"queued", "running", "recovering", "execution_unknown"}

RECOVERY_STATES = {"exited", "execution_unknown", "cancelled"}

def _versioned(row):
    return all(isinstance(row.get(key), str) and row[key] for key in ("launch_id", "revision"))

def _pinned_campaign(row):
    return (row.get("outcome") or {}).get("campaign_id") or row.get("campaign_id")

def can_request_delete(row):
    """Deleting the task does not require a recoverable research target."""
    return _versioned(row) and local_deletion_allowed(row)
