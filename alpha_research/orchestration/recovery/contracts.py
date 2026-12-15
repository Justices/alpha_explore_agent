"""Shared recovery errors and durable evidence helpers."""
import hashlib
from alpha_research.clock import utc_now_iso as _now


class RecoveryError(ValueError):
    """A recovery target is invalid, ambiguous, or requires manual review."""


def _sha256_bytes(value):
    return hashlib.sha256(value).hexdigest()
