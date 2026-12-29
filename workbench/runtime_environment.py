"""Select the newest installed nvm Node for this Workbench process.

Workbench is a Python service. Its model subprocesses inherit this PATH, so
local readiness and execution must resolve the same Node and CLI programs.
"""

import os
import re
from pathlib import Path


_VERSION = re.compile(r"v(\d+)\.(\d+)\.(\d+)")


def latest_nvm_bin(environment, *, home=None, windows=None):
    """Return a verified bin directory, or None when nvm is unavailable."""
    if (os.name == "nt" if windows is None else windows):
        return None
    roots = []
    configured = environment.get("NVM_DIR")
    if configured:
        roots.append(Path(configured).expanduser())
    for entry in environment.get("PATH", "").split(os.pathsep):
        candidate = Path(entry)
        parents = candidate.parents
        if (candidate.name == "bin" and len(parents) >= 4 and _VERSION.fullmatch(parents[0].name)
                and parents[1].name == "node" and parents[2].name == "versions"):
            roots.append(parents[3])
    roots.append((Path.home() if home is None else Path(home)) / ".nvm")
    for root in dict.fromkeys(roots):
        versions = root / "versions" / "node"
        try:
            installed = ((tuple(map(int, match.groups())), directory / "bin")
                         for directory in versions.iterdir()
                         if directory.is_dir()
                         if (match := _VERSION.fullmatch(directory.name)))
            valid = [(version, bin_dir) for version, bin_dir in installed
                     if (bin_dir / "node").is_file() and os.access(bin_dir / "node", os.X_OK)]
        except OSError:
            continue
        if valid:
            return max(valid, key=lambda item: item[0])[1]
    return None


def workbench_environment(environment, *, home=None, windows=None):
    """Return an independent environment with the selected nvm bin first."""
    result = dict(environment)
    selected = latest_nvm_bin(result, home=home, windows=windows)
    if selected is not None:
        entries = [entry for entry in result.get("PATH", "").split(os.pathsep)
                   if entry and Path(entry) != selected]
        result["PATH"] = os.pathsep.join((str(selected), *entries))
    return result, selected
