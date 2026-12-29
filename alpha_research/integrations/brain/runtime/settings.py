"""SimulationSettings owns its injected platform capabilities."""

from alpha_research.integrations.brain.common import PlatformError, path_component
import math
from alpha_research.simulation.settings import to_platform_settings


class SimulationSettings:
    @staticmethod
    def scope(params):
        region = path_component(params.get("region"), "region")
        universe = path_component(params.get("universe"), "universe")
        delay = params.get("delay")
        instrument = params.get("instrument_type", "EQUITY")
        if type(delay) is not int or delay not in (0, 1) or instrument != "EQUITY":
            raise PlatformError("exact EQUITY Region, Universe and Delay are required")
        return {
            "instrumentType": instrument,
            "region": region,
            "universe": universe,
            "delay": delay,
        }

    @staticmethod
    def to_platform(settings):
        return to_platform_settings(settings)

    @staticmethod
    def validate(settings):
        required = (
            "instrument_type",
            "region",
            "universe",
            "delay",
            "decay",
            "neutralization",
            "truncation",
            "pasteurization",
            "unit_handling",
            "nan_handling",
            "language",
            "visualization",
            "max_trade",
        )
        if not isinstance(settings, dict) or any(
            settings.get(key) is None for key in required
        ):
            raise PlatformError("complete effective simulation settings are required")
        if (
            settings["instrument_type"] != "EQUITY"
            or settings["language"] != "FASTEXPR"
        ):
            raise PlatformError(
                "only explicitly validated EQUITY FASTEXPR settings are supported"
            )
        if set(settings) - set(required) - {"test_period"}:
            raise PlatformError("unsupported simulation setting cannot be preserved")
        path_component(settings["region"], "region")
        path_component(settings["universe"], "universe")
        for name in (
            "neutralization",
            "pasteurization",
            "unit_handling",
            "nan_handling",
            "max_trade",
        ):
            path_component(settings[name], name)
        if type(settings["delay"]) is not int or settings["delay"] not in (0, 1):
            raise PlatformError("invalid simulation delay")
        if type(settings["decay"]) is not int or settings["decay"] < 0:
            raise PlatformError("invalid simulation decay")
        truncation = settings["truncation"]
        try:
            valid_truncation = (
                isinstance(truncation, (int, float))
                and not isinstance(truncation, bool)
                and math.isfinite(truncation)
                and 0 <= truncation <= 1
            )
        except OverflowError:
            valid_truncation = False
        if not valid_truncation:
            raise PlatformError("invalid simulation truncation")
        if type(settings["visualization"]) is not bool:
            raise PlatformError("invalid simulation visualization setting")
        period = settings.get("test_period")
        if period is not None and (
            not isinstance(period, str) or not period.strip()
        ):
            raise PlatformError("invalid simulation test period")
        return {"compatible": True, "entry_point": "local_platform_runtime"}
