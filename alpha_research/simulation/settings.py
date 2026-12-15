"""Provider-neutral simulation setting key projection."""
from alpha_research.simulation.matching import SETTING_KEYS


def to_platform_settings(settings):
    """Map canonical simulation settings to platform wire keys."""
    return {
        SETTING_KEYS.get(key, key): value
        for key, value in settings.items()
        if not (key in {"test_period", "testPeriod"} and value is None)
    }
