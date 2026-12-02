"""CLI discovery regressions; no provider requests."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alpha_research.integrations.model.providers.executable import CliModelError
from alpha_research.integrations.model.providers.executable import resolve_cli_executable


class CliResolutionTests(unittest.TestCase):
    def test_windows_npm_payload_layouts(self):
        for layout in ("nested", "hoisted", "legacy", "local"):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as folder:
                prefix = Path(folder) / "npm with spaces"
                package = prefix / "node_modules" / "@openai" / "codex"
                shim = prefix / "codex.cmd"
                if layout == "local":
                    shim = prefix / "node_modules" / ".bin" / "codex.cmd"
                root = (package if layout == "legacy" else
                        package.parent / "codex-win32-x64" if layout == "hoisted" else
                        package / "node_modules" / "@openai" / "codex-win32-x64")
                binary = root / "vendor" / "x86_64-pc-windows-msvc" / "bin" / "codex.exe"
                def find(name, *, path):
                    self.assertEqual(path, str(prefix))
                    return str(shim) if name == "codex" else None
                with patch("platform.machine", return_value="AMD64"), \
                     patch.object(Path, "is_file", autospec=True,
                                  side_effect=lambda candidate: candidate == binary):
                    self.assertEqual(resolve_cli_executable(
                        "codex_cli", "codex", {"Path": str(prefix)},
                        which=find, windows=True), str(binary.resolve()))

    def test_missing_payload_does_not_execute_shim(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(CliModelError, "native executable path"):
                resolve_cli_executable("codex_cli", "codex", {}, windows=True,
                                       which=lambda name, **kw: str(Path(folder) / "codex.cmd"))

    def test_posix_and_explicit_native_paths(self):
        for windows, binary in ((False, "/usr/local/bin/codex"), (True, "C:/tools/codex.exe")):
            with self.subTest(windows=windows):
                self.assertEqual(resolve_cli_executable(
                    "codex_cli", binary, {}, windows=windows,
                    which=lambda name, **kw: name), binary)

    def test_explicit_missing_path_does_not_fallback(self):
        with self.assertRaises(CliModelError):
            resolve_cli_executable("codex_cli", "missing/codex.exe", {},
                                   windows=True, which=lambda name, **kw: None)
