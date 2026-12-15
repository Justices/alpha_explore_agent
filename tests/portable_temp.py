"""Windows long-path cleanup for test fixture directories.

Production state keeps logical paths. Only recursive test cleanup needs native
long-path spelling after fixtures create deeply nested content-addressed files.
"""
from tempfile import TemporaryDirectory as _TemporaryDirectory

from alpha_research.state.filesystem import LocalFileSystem


class TemporaryDirectory(_TemporaryDirectory):
    @classmethod
    def _rmtree(cls, name, ignore_errors=False, repeated=False):
        return super()._rmtree(LocalFileSystem.path(name), ignore_errors=ignore_errors,
                               repeated=repeated)
