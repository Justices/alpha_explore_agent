"""File-backed state (AGENT_DESIGN.md §5.4): atomic JSON state,
pre-registration hashing/locking, stop flag.

Processes hold no unique state in memory: everything needed to resume
lives in these files (NFR-01).
"""

import hashlib
import json
import os
import tempfile
from pathlib import Path

from alpha_research.state import paths
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.operation_lock import SubmissionGate


def atomic_write_json(path: Path, data) -> None:
    """Publish one complete JSON value with a unique, fsynced temp file.

    The caller remains responsible for serializing concurrent read/modify/
    write transactions. Distinct temporary names prevent concurrent writers
    from truncating each other's unfinished payloads.
    """
    path = LocalFileSystem.path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    # Keep the temporary basename short even when the destination includes
    # a full evidence hash under deeply nested case directories.
    fd, temporary = tempfile.mkstemp(prefix=".json.tmp-", dir=path.parent)
    tmp_path = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        # POSIX rename durability also requires syncing the directory entry.
        # Windows does not support opening directories this way.
        if os.name == "posix":
            directory_fd = os.open(
                path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        tmp_path.unlink(missing_ok=True)


def read_json(path: Path, default=None):
    try:
        return json.loads(LocalFileSystem.path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


# --- research state -------------------------------------------------------


def research_state_path() -> Path:
    return paths.state_dir() / "research_state.json"


def load_research_state() -> dict:
    return read_json(research_state_path(), default={
        "current_dataset": None,
        "dataset_state": None,
        "selection_mode": None,
        "locked": False,
        "current_batch": None,      # batch timestamp prefix
        "auth_mode": "auto",        # FR-12 default: automatic authorization
        "alphas": {},               # alpha_id -> alpha state (see gatekeeper)
    })


def save_research_state(state: dict) -> None:
    atomic_write_json(research_state_path(), state)


# --- pre-registration locking (FR-06 / design §6.4) ------------------------


def file_sha256(path: Path) -> str:
    return hashlib.sha256(LocalFileSystem.path(path).read_bytes()).hexdigest()


def lock_prereg(prereg_path: Path, state: dict) -> str:
    """Record the prereg hash in state; later edits become detectable."""
    digest = file_sha256(prereg_path)
    state.setdefault("prereg_hashes", {})[str(prereg_path)] = digest
    return digest


def verify_prereg(prereg_path: Path, state: dict) -> bool:
    recorded = state.get("prereg_hashes", {}).get(str(prereg_path))
    return recorded is not None and recorded == file_sha256(prereg_path)


# --- stop flag (FR-12 / design §6.5) ---------------------------------------


def stop_flag_path() -> Path:
    return paths.state_dir() / "stop.flag"


class StopSignals:
    """Check the shared stop flag and an optional Workbench launch flag."""

    def __init__(self, state_dir):
        self.global_flag = Path(state_dir) / "stop.flag"
        launch_flag = os.environ.get("ALPHA_RESEARCH_LAUNCH_STOP")
        self.launch_flag = Path(launch_flag) if launch_flag else None
        self.extra_stop = None

    def exists(self):
        # exists() follows symlinks, so a dangling stop link must count
        # as active rather than allowing a stopped run to continue.
        global_flag = LocalFileSystem.path(self.global_flag)
        launch_flag = LocalFileSystem.path(self.launch_flag) if self.launch_flag else None
        return (
            bool(self.extra_stop and self.extra_stop())
            or global_flag.exists() or global_flag.is_symlink()
            or bool(launch_flag and (
                launch_flag.exists() or launch_flag.is_symlink()))
        )


def update_stop_flag(path: Path, stopped: bool) -> None:
    path = LocalFileSystem.path(path)
    with SubmissionGate(path.parent):
        # A resume must not silently remove an untrusted dangling stop link.
        if path.is_symlink():
            raise ValueError("refusing to overwrite a symlinked stop flag")
        if stopped:
            path.write_text("stop\n", encoding="utf-8")
        else:
            path.unlink(missing_ok=True)


def set_stop() -> None:
    update_stop_flag(stop_flag_path(), True)


def clear_stop() -> None:
    update_stop_flag(stop_flag_path(), False)


def stop_requested() -> bool:
    path = LocalFileSystem.path(stop_flag_path())
    return path.exists() or path.is_symlink()
