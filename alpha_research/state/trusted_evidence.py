"""Provider-neutral, symlink-aware access to trusted local evidence files.

This belongs to the state/infrastructure layer so knowledge, model replay and
other evidence owners can share the same filesystem safety contract without
depending on one another's adapter packages.
"""
import errno
import json
import os
import stat
from contextlib import contextmanager
from pathlib import Path

from alpha_research.state.filesystem import LocalFileSystem


class TrustedEvidenceError(RuntimeError):
    """A path or opened object does not satisfy the trusted evidence contract."""


def check_trusted_path(path, *, label="evidence"):
    """Reject symlinks in the final path or any parent, even when absent."""
    path = Path(path)
    if path.is_absolute():
        if os.name == "nt":
            native = LocalFileSystem.path(path)
            if native.resolve() == native:
                return path
        else:
            resolved = path.resolve()
            if resolved == path:
                return path
    raise TrustedEvidenceError(f"{label} escapes trusted evidence path")


@contextmanager
def open_trusted_directory(path, *, label="evidence directory"):
    """Pin the destination directory against symlink replacement on POSIX."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise TrustedEvidenceError(f"{label} is not the trusted evidence path")
    if os.name != "posix":
        check_trusted_path(path, label=label)
        yield None
        return
    fd = None
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(path.anchor, flags)
        for part in path.parts[1:]:
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise TrustedEvidenceError(
                f"{label} is not the trusted evidence path"
            ) from exc
        raise
    finally:
        if fd is not None:
            os.close(fd)


@contextmanager
def open_trusted_evidence(path, *, label="evidence"):
    """Open one checked regular file without a symlink-swap read on POSIX.

    POSIX: walk absolute path components via pinned directory descriptors,
    O_DIRECTORY and O_NOFOLLOW. The final descriptor is also O_NOFOLLOW.
    Windows: compare the opened file ID to the path's no-follow stat and
    recheck the full path. Windows remains best-effort against active swaps.
    """
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise TrustedEvidenceError(f"{label} is not the trusted evidence path")
    if os.name == "posix":
        with open_trusted_directory(path.parent, label=label) as directory_fd:
            try:
                # A FIFO must not block before the regular-file fstat check.
                fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=directory_fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise TrustedEvidenceError(
                        f"{label} is not the trusted evidence path"
                    ) from exc
                raise
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise TrustedEvidenceError(
                        f"{label} is not a regular evidence file"
                    )
                with os.fdopen(fd, "rb") as handle:
                    fd = None
                    yield handle
            finally:
                if fd is not None:
                    os.close(fd)
    else:
        # Detect reparse points swapped into any path component immediately
        # before or after opening. This is not equivalent to POSIX openat.
        check_trusted_path(path, label=label)
        native = LocalFileSystem.path(path)
        fd = os.open(native, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        try:
            opened = os.fstat(fd)
            check_trusted_path(path, label=label)
            linked = os.stat(native, follow_symlinks=False)
            if (not stat.S_ISREG(opened.st_mode)
                    or (opened.st_dev, opened.st_ino)
                       != (linked.st_dev, linked.st_ino)):
                raise TrustedEvidenceError(
                    f"{label} changed during evidence open"
                )
            with os.fdopen(fd, "rb") as handle:
                fd = None
                yield handle
        finally:
            if fd is not None:
                os.close(fd)


def read_trusted_json(path, *, label="evidence"):
    """Parse exactly the file opened by the trusted descriptor."""
    with open_trusted_evidence(path, label=label) as handle:
        return json.load(handle)
