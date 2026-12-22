from datetime import datetime

from alpha_research.domain.simulation_limits import MAX_SLOTS

READ_ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, AttributeError)

def task_slots(row, platform):
    """Complete the observed occupancy with the task's actual allocation."""
    requested = row.get("slots")
    requested = requested if type(requested) is int and 0 <= requested <= MAX_SLOTS else 0
    allocated = row.get("reserved_slots")
    pending = row.get("pending_simulations")
    seats = max(requested, allocated or 0, pending or 0)
    observations = platform.get("occupied_slots")
    confirmed = isinstance(observations, list) and len(observations) == pending
    occupied = {slot["number"]: slot for slot in observations} if confirmed else {}
    slots = []
    for number in range(1, max(seats, max(occupied, default=0)) + 1):
        if number in occupied:
            slots.append(occupied[number])
            continue
        if allocated is None or pending is None or (pending and not confirmed):
            state = "unavailable"
        elif number <= allocated:
            state = "idle"
        else:
            state = "unallocated"
        slots.append(dict(number=number, state=state, expressions=0 if state == "idle" else None,
                          dataset_id=None, kind=None))
    return slots

def _time(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.timestamp() if stamp.tzinfo is not None else None
    except (OSError, ValueError, OverflowError):
        return None
