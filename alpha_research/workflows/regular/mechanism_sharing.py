import re

from alpha_research.state.fingerprint import fingerprint_json

EXPORT_KIND = "verified_mechanism_batch_v1"

TASK_SCAN_LIMIT = 64

EXPORT_SCAN_LIMIT = 24

_BATCH = re.compile(r"[0-9]{8}_[0-9]{6}_[0-9a-f]{8}")

def _namespace(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None

def _scope_key(context):
    return fingerprint_json({"dataset_id": context.dataset_id, "scope": context.scope,
                             "research_type": context.research_type})
