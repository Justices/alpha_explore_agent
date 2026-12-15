"""Small pure text predicates shared by domain validation."""

def nonempty_text(value):
    """Return whether a value is a non-empty string after whitespace trimming."""
    return isinstance(value, str) and bool(value.strip())
