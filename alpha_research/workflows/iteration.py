import hashlib

import json

import re

from datetime import datetime, timezone, timedelta

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")

_HEX64 = re.compile(r"[0-9a-f]{64}\Z")

_TERMINAL = {"COMPLETED", "PARTIAL", "BLOCKED", "STOPPED"}

class IterationError(ValueError):
    """Invalid or conflicting research iteration state."""

def _now(previous=None):
    value = datetime.now(timezone.utc)
    if previous:
        prior = datetime.fromisoformat(previous)
        if value <= prior:
            value = prior + timedelta(microseconds=1)
    return value.isoformat()

def _hash(value):
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()

def _nonempty(value, name):
    if not isinstance(value, str) or not value.strip():
        raise IterationError(name + " must be a nonempty string")
    return value
