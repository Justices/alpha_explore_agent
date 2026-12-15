"""Read-only validation of frozen, account-bound mechanism history snapshots."""

from alpha_research.knowledge.mechanisms import MEMORY_CONTRACT
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import read_json
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.semantic_analysis import semantic_definition_inputs

HISTORY_LIMIT = 12


def read_history_snapshot(context):
    path = context.batch_dir / "mechanism_history_snapshot.json"
    if not path.is_file() or path.is_symlink():
        raise BatchRecoveryRequired("frozen mechanism history is missing")
    record = read_json(path)
    source_sha = fingerprint_json(semantic_definition_inputs(context))
    if (not isinstance(record, dict) or record.get("contract") != MEMORY_CONTRACT
            or record.get("source_sha256") != source_sha
            or not isinstance(record.get("observations"), list)
            or len(record["observations"]) > HISTORY_LIMIT
            or record.get("research_id") != context.research_id):
        raise BatchRecoveryRequired("saved mechanism history does not match captured sources")
    return record


def load_history(context, expected_sha):
    record = read_history_snapshot(context)
    if fingerprint_json(record) != expected_sha:
        raise BatchRecoveryRequired("frozen mechanism history fingerprint changed")
    return record["observations"]
