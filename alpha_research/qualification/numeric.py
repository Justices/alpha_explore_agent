"""Finite numeric parsing shared by Candidate and Preferred gates."""

import math


def finite_number(value):
    """Return a finite float; reject booleans, malformed and non-finite values."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None
