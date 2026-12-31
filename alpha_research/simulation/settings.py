"""Provider-neutral simulation setting key projection."""
from alpha_research.simulation.matching import SETTING_KEYS


def to_platform_settings(settings):
    """Map canonical simulation settings to platform wire keys."""
    return {
        SETTING_KEYS.get(key, key): value
        for key, value in settings.items()
        if not (key in {"test_period", "testPeriod"} and value is None)
    }


def simulation_family(kind, source_type):
    """Optimization inherits the source family. Diagnostics use Regular payloads."""
    if kind == "optimization":
        if source_type not in ("REGULAR", "SUPER"):
            raise ValueError("Missing optimization source family")
        return source_type
    if kind == "super":
        return "SUPER"
    if kind in ("regular", "diagnostic"):
        return "REGULAR"
    raise ValueError("Unknown simulation kind")


def simulation_payload(family, settings, variant):
    """Use the same wire definition for a branch precheck and its published member."""
    if family == "REGULAR":
        parts = {"regular": variant["expression"]}
    elif family == "SUPER":
        parts = {"selection": variant["selection"], "combo": variant["combo"]}
    else:
        raise ValueError("Unknown Alpha family")
    return {"type": family, "settings": to_platform_settings(settings), **parts}
