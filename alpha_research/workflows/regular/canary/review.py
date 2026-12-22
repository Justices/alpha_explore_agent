import math

def _number(value):
    if isinstance(value, bool) or type(value) not in (int, float) or not math.isfinite(value):
        return None
    return float(value)
