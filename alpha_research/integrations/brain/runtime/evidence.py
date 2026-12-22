"""Strict local evidence and platform recovery reference readers."""

import re
from urllib.parse import urlsplit
from alpha_research.integrations.brain.common import PlatformError


def simulation_path(value):
    if not isinstance(value, str):
        raise PlatformError("invalid simulation recovery location")
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc:
        if (
            parsed.scheme != "https"
            or parsed.hostname != "api.worldquantbrain.com"
            or parsed.port not in (None, 443)
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise PlatformError("invalid simulation recovery origin")
        value = parsed.path
    if not re.fullmatch(r"/simulations/[A-Za-z0-9_-]+", value):
        raise PlatformError("invalid simulation recovery location")
    return value
