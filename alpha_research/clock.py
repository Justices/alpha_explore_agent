"""Shared UTC wall-clock timestamp formatting for durable records."""

from datetime import datetime, timezone


def utc_now_iso():
    """Return an offset-aware UTC timestamp suitable for persisted records."""
    return datetime.now(timezone.utc).isoformat()
