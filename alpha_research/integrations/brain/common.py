"""Shared errors and validation primitives for the BRAIN integration."""
import re

from alpha_research.domain.platform_failures import (
    PlatformError, ManualCatalogRequired,
    NETWORK_FAILURE_MESSAGES, SIMULATION_FAILURE_MESSAGES,
)


class PlatformNetworkError(PlatformError):
    """Fixed, safe diagnostics that survive the driver boundary."""

    def __init__(self, code, *, recovery_code=None):
        self.code = code
        self.recovery_code = code if recovery_code is None else recovery_code
        if self.recovery_code not in NETWORK_FAILURE_MESSAGES:
            raise ValueError("unknown network recovery code")
        super().__init__(NETWORK_FAILURE_MESSAGES[code])


SIMULATION_TERMINAL_FAILURES = frozenset({
    "ERROR", "FAIL", "FAILED", "CANCELLED", "CANCELED", "REJECTED", "KILLED",
})


class PlatformSimulationError(PlatformError):
    """A platform terminal response; distinct from an unknown POST or failed GET."""

    def __init__(self, location, response, *, code=None):
        self.location = location
        self.response = response
        message = response.get("message") if isinstance(response, dict) else None
        resource = (isinstance(message, str) and message.strip().casefold()
                    == "your simulation probably took too much resource.")
        self.code = code or ("SIMULATION_RESOURCE_LIMIT" if resource else "SIMULATION_PLATFORM_FAILED")
        if self.code not in SIMULATION_FAILURE_MESSAGES:
            raise ValueError("unknown simulation failure code")
        super().__init__(SIMULATION_FAILURE_MESSAGES[self.code])


def path_component(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise PlatformError(f"invalid {label}")
    return value
