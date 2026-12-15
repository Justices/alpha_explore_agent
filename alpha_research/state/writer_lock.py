"""Process-wide writer lock for the research state directory."""

from datetime import datetime
import json
import os
from pathlib import Path
from alpha_research.state.filesystem import LocalFileSystem


class WriterLockError(RuntimeError):
    pass


class SingleWriterLock:
    """Hold an OS lock for a mutating CLI operation; stale files are harmless."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.handle = None
        self._windows = os.name == "nt"

    @staticmethod
    def _check_path(path):
        path = LocalFileSystem.path(path)
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ValueError("writer lease cannot traverse a symlink")

    @staticmethod
    def is_held(path):
        """Probe an existing lease without creating or rewriting any file."""
        path = LocalFileSystem.path(path)
        SingleWriterLock._check_path(path)
        try:
            handle = path.open("r+b")
        except FileNotFoundError:
            return False
        with handle:
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (OSError, BlockingIOError):
                return True
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            return False

    def __enter__(self):
        self._check_path(self.path)
        native = LocalFileSystem.path(self.path)
        native.parent.mkdir(parents=True, exist_ok=True)
        # Avoid O_APPEND: writing metadata must not append to the lock byte.
        # os.open creates the file atomically without truncating another owner.
        self.handle = os.fdopen(
            os.open(native, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600), "r+b"
        )
        try:
            # Windows byte-range locks can cover a byte beyond EOF. Do not
            # pre-initialize an empty file: another owner may already hold
            # its first byte, making a pre-lock write fail with EACCES.
            # All lockfile writes happen only AFTER the OS lock is acquired.
            self.handle.seek(0)
            if self._windows:
                import msvcrt

                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError) as exc:
            self.handle.close()
            self.handle = None
            raise WriterLockError(
                "another research writer holds the state lock"
            ) from exc

        try:
            metadata = {
                "pid": os.getpid(),
                "acquired_at": datetime.now().astimezone().isoformat(),
            }
            self.handle.seek(0)
            self.handle.write(json.dumps(metadata).encode("utf-8"))
            self.handle.truncate()
            self.handle.flush()
            os.fsync(self.handle.fileno())
        except BaseException:
            # A metadata failure after OS acquisition must release its lock.
            if self._windows:
                import msvcrt

                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None
            raise
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.handle is None:
            return False
        # Never temporarily expose a zero-byte lockfile to contenders.
        self.handle.seek(0)
        self.handle.write(b"\0")
        self.handle.truncate(1)
        self.handle.flush()
        if self._windows:
            import msvcrt

            self.handle.seek(0)
            msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        self.handle.close()
        self.handle = None
        return False
