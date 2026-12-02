"""Shared errors and validation primitives for the BRAIN integration."""
import re


class PlatformError(RuntimeError):
    pass


class ManualCatalogRequired(PlatformError):
    """No valid local metadata snapshot; remote pull requires explicit action."""


def _component(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise PlatformError(f"invalid {label}")
    return value
