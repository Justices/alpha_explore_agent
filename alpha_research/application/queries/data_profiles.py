from datetime import datetime, timedelta

import math

import re

from alpha_research.knowledge.field_profiles import DIMENSIONS

COMPONENT = re.compile(r"[A-Za-z0-9_-]+")

DIGEST = re.compile(r"[0-9a-f]{64}")

def _component(value):
    if not isinstance(value, str) or not COMPONENT.fullmatch(value):
        raise ValueError("画像范围参数无效")
    return value

def _time(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None

def _status(value, now):
    stamp = _time(value)
    if stamp is None or stamp > now:
        return None
    return "STALE" if now - stamp > timedelta(days=7) else "CACHED"

def _scalar(row, key):
    value = row.get(key)
    if type(value) is float and not math.isfinite(value):
        return None
    return value if type(value) in (str, int, float, bool) else None

def _diagnostic_projection(profile, stored):
    """Use the same saved evidence in local and catalog field views."""
    return {
        "diagnostics": {key: profile["diagnostics"].get(key, {"status": "UNKNOWN"})
                        for key in DIMENSIONS},
        "publication_lag": _scalar(profile, "publication_lag"),
        "profile_status": stored["status"] if stored else "CATALOG_ONLY",
        "profile_observed_at": stored["observed_at"] if stored else None,
        "profile_sha256": stored["sha256"] if stored else None,
        "profile_scope": stored["effective_scope"] if stored else None,
    }
