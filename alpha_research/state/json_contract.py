def _no_duplicate_fields(pairs):
    output = {}
    for key, value in pairs:
        if key in output:
            raise ValueError("duplicate JSON field")
        output[key] = value
    return output

def _forbid_nonfinite(_value):
    raise ValueError("nonfinite JSON number")
