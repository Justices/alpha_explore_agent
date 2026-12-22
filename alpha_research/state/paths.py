"""Deployment config and explicitly supplied credential paths only."""
import os
import re
from pathlib import Path

def expand_path(value) -> Path:
    """Expand a user path consistently on Windows, macOS, and Linux."""
    raw = os.path.expandvars(os.fspath(value))
    # Also accept Windows-style %NAME% values in config files used on POSIX.
    raw = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%",
                 lambda match: os.environ.get(match.group(1), match.group(0)), raw)
    return Path(raw).expanduser()
