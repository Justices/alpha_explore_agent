"""Shared errors and validation primitives for the BRAIN integration."""
import re

from alpha_research.domain.platform_failures import (
    PlatformError,
    NETWORK_FAILURE_MESSAGES,
)


class PlatformNetworkError(PlatformError):
    """Fixed diagnostics for network recovery."""

    def __init__(self, code, *, recovery_code=None):
        self.code = code
        self.recovery_code = code if recovery_code is None else recovery_code
        if self.recovery_code not in NETWORK_FAILURE_MESSAGES:
            raise ValueError("unknown network recovery code")
        super().__init__(NETWORK_FAILURE_MESSAGES[code])


SIMULATION_TERMINAL_FAILURES = frozenset({
    "ERROR", "FAIL", "FAILED", "CANCELLED", "CANCELED", "REJECTED", "KILLED",
})


def path_component(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise PlatformError(f"invalid {label}")
    return value
