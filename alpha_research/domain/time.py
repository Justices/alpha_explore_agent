"""Monotonic, timezone-aware timestamps for durable domain transitions."""

from datetime import datetime, timedelta, timezone


def advanced_time(previous=None):
    now = datetime.now(timezone.utc)
    if previous is not None:
        before = datetime.fromisoformat(previous)
        if before.tzinfo is None:
            raise ValueError("execution timestamps require a timezone")
        now = max(now, before + timedelta(microseconds=1))
    return now.isoformat()
