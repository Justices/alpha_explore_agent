"""Shared path-safety contract for local evidence repositories."""

from pathlib import Path
import unittest

from tests.portable_temp import TemporaryDirectory
from alpha_research.state.filesystem import LocalFileSystem


class LocalFileSystemSafetyTests(unittest.TestCase):
    def test_regular_path_without_symlink_ancestors_is_safe(self):
        with TemporaryDirectory() as root:
            target = Path(root).resolve() / "nested" / "record.json"
            self.assertTrue(LocalFileSystem.is_symlink_free(target))

    def test_symlink_in_any_ancestor_makes_path_unsafe(self):
        with TemporaryDirectory() as root:
            root = Path(root).resolve()
            target = root / "target"
            target.mkdir()
            link = root / "linked"
            try:
                link.symlink_to(target, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlinks unavailable on this runner: {exc}")
            self.assertFalse(LocalFileSystem.is_symlink_free(link / "record.json"))
            self.assertFalse(LocalFileSystem.is_symlink_free(link))


if __name__ == "__main__":
    unittest.main()
