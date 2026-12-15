"""Strict local evidence and platform recovery reference readers."""

from alpha_research.state.filesystem import LocalFileSystem
import json
import re
from urllib.parse import urlsplit
from alpha_research.integrations.brain.common import PlatformError


def read_platform_json(path):
    try:
        return json.loads(LocalFileSystem.path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PlatformError(f"local evidence is unavailable: {path.name}") from exc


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
