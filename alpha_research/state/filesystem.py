"""Native filesystem spelling without changing durable evidence references."""

import os
from pathlib import Path


class LocalFileSystem:
    """Adapt only OS I/O paths; domain identities keep their original spelling."""

    @classmethod
    def is_symlink_free(cls, value):
        """Reject a path when it or any existing ancestor is a symlink."""
        path = Path(value)
        return not any(cls.path(item).is_symlink() for item in (path, *path.parents))

    @staticmethod
    def path(value):
        path = Path(value)
        if os.name != "nt":
            return path
        absolute = str(path.absolute())
        if absolute.startswith(("\\\\?\\", "\\\\.\\")):
            return path
        return Path("\\\\?\\UNC\\" + absolute[2:] if absolute.startswith("\\\\")
                    else "\\\\?\\" + absolute)

    @staticmethod
    def logical(value):
        """Remove the native I/O prefix before storing an evidence reference."""
        value = str(value)
        if os.name == "nt":
            if value.startswith("\\\\?\\UNC\\"):
                value = "\\\\" + value[8:]
            elif value.startswith("\\\\?\\"):
                value = value[4:]
        return Path(value)

    @classmethod
    def resolve(cls, value, *, strict=False):
        return cls.logical(cls.path(value).resolve(strict=strict))

    @classmethod
    def rglob(cls, root, pattern):
        for path in cls.path(root).rglob(pattern):
            yield cls.logical(path)

    @classmethod
    def glob(cls, root, pattern):
        for path in cls.path(root).glob(pattern):
            yield cls.logical(path)

    @classmethod
    def iterdir(cls, root):
        for path in cls.path(root).iterdir():
            yield cls.logical(path)
