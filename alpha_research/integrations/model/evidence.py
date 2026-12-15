"""Model-specific identity checks over provider-neutral trusted evidence I/O."""
from contextlib import contextmanager
import re
from pathlib import Path

from alpha_research.integrations.model.errors import ModelError
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.trusted_evidence import (
    TrustedEvidenceError,
    check_trusted_path as _check_trusted_path,
    open_trusted_directory as _open_trusted_directory,
    open_trusted_evidence as _open_trusted_evidence,
    read_trusted_json as _read_trusted_json,
)


_CALL_ID = re.compile(r"[0-9a-f]{32}\\Z")


def check_trusted_path(path, *, label):
    """Preserve the model adapter's public error contract."""
    try:
        return _check_trusted_path(path, label=f"model {label}")
    except TrustedEvidenceError as exc:
        raise ModelError(str(exc)) from exc


def _check_manifest_leaf(reference, expected, *, label):
    """Check one filename after its parent was checked exactly once."""
    if not isinstance(reference, str) or reference != str(expected):
        raise ModelError(f"model {label} is not the trusted evidence path")
    if LocalFileSystem.path(expected).is_symlink():
        raise ModelError(f"model {label} is not the trusted evidence path")
    return expected


def trusted_replay_paths(batch_dir, calls_root, row):
    """Return canonical local artifacts after validating every manifest ref."""
    if not isinstance(row, dict):
        raise ModelError("existing batch model manifest has invalid call entries")
    call_id = row.get("call_id")
    if not isinstance(call_id, str) or _CALL_ID.fullmatch(call_id) is None:
        raise ModelError("existing batch model manifest has invalid call entries")
    batch = check_trusted_path(batch_dir, label="batch directory")
    calls = check_trusted_path(calls_root, label="global calls directory")
    copied = check_trusted_path(batch / "model_calls", label="batch evidence directory")
    if not isinstance(row.get("session_id"), str) or _CALL_ID.fullmatch(row["session_id"]) is None:
        raise ModelError("existing batch model manifest has invalid session identity")
    paths = {
        "context_ref": copied / f"{call_id}.context.json",
        "record_ref": copied / f"{call_id}.record.json",
        "response_ref": copied / f"{call_id}.response.json",
        "global_record_ref": calls / f"{call_id}.record.json",
        "global_response_ref": calls / f"{call_id}.response.json",
    }
    for key, expected in paths.items():
        _check_manifest_leaf(row.get(key), expected, label=key)
    context = calls / f"{call_id}.context.json"
    if LocalFileSystem.path(context).is_symlink():
        raise ModelError("model global_context_ref is not the trusted evidence path")
    paths["global_context_ref"] = context
    return paths


@contextmanager
def open_trusted_directory(path, *, label="evidence directory"):
    """Model error adapter for the shared trusted-directory contract."""
    try:
        with _open_trusted_directory(path, label=f"model {label}") as directory_fd:
            yield directory_fd
    except TrustedEvidenceError as exc:
        raise ModelError(str(exc)) from exc


@contextmanager
def open_trusted_evidence(path, *, label="evidence"):
    """Model error adapter for the shared trusted-file contract."""
    try:
        with _open_trusted_evidence(path, label=f"model {label}") as handle:
            yield handle
    except TrustedEvidenceError as exc:
        raise ModelError(str(exc)) from exc


def read_trusted_json(path, *, label="evidence"):
    """Parse trusted evidence while preserving the historical ModelError type."""
    try:
        return _read_trusted_json(path, label=f"model {label}")
    except TrustedEvidenceError as exc:
        raise ModelError(str(exc)) from exc
