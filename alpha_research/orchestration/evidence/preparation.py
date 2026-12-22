PREPARATION_SCHEMA_VERSION = 1

_ROOT_FOLDER = "research_preparation"

PREPARATION_COMPLETED = "RESEARCH_PREPARED_OFFLINE"

_ALLOWED = {"super", "optimization"}

_JOURNAL_FIELDS = frozenset(
    {
        "schema_version",
        "task_id",
        "workflow",
        "request_sha256",
        "mode",
        "status",
        "manifest_sha256",
        "failure_type",
        "model_response_sha256",
        "catalog_reads",
        "state_sha256",
    }
)
