"""Read-side Retry-After parsing. Each operation owns its stopping policy."""

import math
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


def retry_seconds(raw, *, default):
    """Respect delta-seconds or HTTP-date; avoid tight loops on short 429s."""
    try:
        seconds = float(raw)
    except (TypeError, ValueError, OverflowError):
        try:
            date = parsedate_to_datetime(raw)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = (date - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError, AttributeError):
            seconds = default
    return seconds if math.isfinite(seconds) else default
