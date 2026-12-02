"""Shared recovery errors and durable evidence helpers."""
import hashlib
from datetime import datetime, timezone


class RecoveryError(ValueError):
    """A recovery target is invalid, ambiguous, or requires manual review."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _sha256_bytes(value):
    return hashlib.sha256(value).hexdigest()
