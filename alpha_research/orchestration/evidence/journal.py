import hashlib

import json

SCHEMA_VERSION = 1

def _canonical(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")

def _sha256(value):
    return hashlib.sha256(value).hexdigest()

class ExecutionEventJournalError(ValueError):
    pass
