from alpha_research.errors import ResearchError

from alpha_research.domain.simulation_limits import MAX_SLOTS

def available_slots(gateway, *, diagnostics=False):
    """Read-only scheduling hint. The account gate still owns final admission."""
    slot_state = gateway.call("simulation_slots", **({"include_diagnostics": True} if diagnostics else {}))
    if (not isinstance(slot_state, dict) or slot_state.get("limit") != MAX_SLOTS
            or type(slot_state.get("available")) is not int
            or not 0 <= slot_state["available"] <= MAX_SLOTS):
        raise ResearchError("simulation slot state unavailable")
    return slot_state

def supports_deferred(gateway, execution_context):
    return ((execution_context is None or not execution_context.controlled)
            and getattr(gateway, "supports_deferred_simulations", False) is True)
