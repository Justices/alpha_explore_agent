# Locate native CLI agents without invoking a provider.
import os
import platform
from pathlib import Path
import shutil


class CliModelError(RuntimeError):
    def __init__(self, message, *, reason=None, exit_code=None):
        super().__init__(message)
        self.reason = reason
        self.exit_code = exit_code


def resolve_cli_executable(provider, name, environ, *, which=None, windows=None):
    """Resolve the same native command for readiness checks and execution."""
    find = shutil.which if which is None else which
    windows = os.name == "nt" if windows is None else windows
    path = next((v for k, v in environ.items() if k.upper() == "PATH"), "")
    name = os.path.expandvars(os.path.expanduser(name))
    native_name = name + ".exe" if windows and not Path(name).suffix else name
    executable = find(native_name, path=path)
    if executable and (not windows or Path(executable).suffix.lower() == ".exe"):
        return executable
    # npm exposes a .cmd shim on Windows. Locate its native payload without
    # executing a shell or parsing arbitrary commands from the shim.
    shim = executable or (find(name, path=path) if windows else None)
    if windows and provider == "codex_cli" and shim:
        shim = Path(shim)
        if shim.name.lower() in {"codex", "codex.cmd", "codex.ps1"}:
            package = shim.parent / "node_modules" / "@openai" / "codex"
            if shim.parent.name.lower() == ".bin":
                package = shim.parent.parent / "@openai" / "codex"
            machine = platform.machine().lower()
            target = {"amd64": ("x64", "x86_64"), "x86_64": ("x64", "x86_64"),
                      "arm64": ("arm64", "aarch64"), "aarch64": ("arm64", "aarch64")}.get(machine)
            if target:
                arch, triple = target
                roots = [package / "node_modules" / "@openai" / f"codex-win32-{arch}",
                         package.parent / f"codex-win32-{arch}", package]
                for root in roots:
                    for subdir in ("bin", "codex"):
                        candidate = root / "vendor" / f"{triple}-pc-windows-msvc" / subdir / "codex.exe"
                        if candidate.is_file():
                            return str(candidate.resolve())
    raise CliModelError(
        f"{provider} executable unavailable; install the CLI on PATH or set "
        "the backend executable to its native executable path")


