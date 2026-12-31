"""Account reservations and request size are independent platform limits."""

MAX_SLOTS = 8
GROUP_SIZE = 8
SIMULATION_TERMINAL_FAILURES = frozenset({
    "ERROR", "FAIL", "FAILED", "CANCELLED", "CANCELED", "REJECTED", "KILLED",
})


def simulation_slots(value):
    """Positive requests only. Zero is reserved for separate read-only admission."""
    if type(value) is not int or not 1 <= value <= MAX_SLOTS:
        raise ValueError(f"simulation slots must be an integer from 1 to {MAX_SLOTS}")
    return value
