"""Independent authority latch. Contradictory or missing facts never permit dispatch."""

from typing import NamedTuple


GLOBAL_SCOPE = "GLOBAL"
ARMED = "ARMED"
STOPPED = "STOPPED"


class StopControl(NamedTuple):
    state: str
    event_id: str | None
    stopped_at: str | None


def is_armed(control):
    return (control is not None and control.state == ARMED
            and control.event_id is None and control.stopped_at is None)


def is_stopped(control):
    return (control is not None and control.state == STOPPED
            and isinstance(control.event_id, str) and bool(control.event_id)
            and isinstance(control.stopped_at, str) and bool(control.stopped_at))


def verified_control(controls, events):
    """Verify the sole control and its complete event history in one transaction."""
    if len(controls) != 1:
        return None
    scope, state, event_id, stopped_at = controls[0]
    if scope != GLOBAL_SCOPE:
        return None
    control = StopControl(state, event_id, stopped_at)
    if is_armed(control) and not events:
        return control
    if is_stopped(control) and events == [(scope, event_id, stopped_at)]:
        return control
    return None
