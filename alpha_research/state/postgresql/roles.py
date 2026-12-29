"""Deployment role names and the corresponding runtime configuration keys."""

CATALOG = {"READ": "catalog_reader", "CATALOG": "catalog_writer", "EVIDENCE": "catalog_evidence"}
TASKS = {
    "TASK_READ": "task_reader", "SUPERVISOR": "task_supervisor", "DISPATCH": "task_dispatcher",
    "MODEL": "task_model", "RUNTIME": "task_runtime", "REVIEW": "task_review", "PROFILE": "task_profile",
    "EXPORT": "task_export", "MANUAL": "task_manual", "CLEANUP": "task_cleanup", "OFFLINE": "task_offline",
    "CONTROL": "task_control", "OBSERVER": "task_observer", "DISPOSITION": "task_disposition",
    "TAGS": "task_tags",
}
LOGINS = {**CATALOG, **TASKS}
RESEARCH_ROLES = tuple(LOGINS)
