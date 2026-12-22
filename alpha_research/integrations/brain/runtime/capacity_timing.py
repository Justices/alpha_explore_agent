from datetime import datetime

def _time(value):
    if not isinstance(value, str):
        raise ValueError("missing observation timestamp")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("observation timestamp must include an offset")
    return result
