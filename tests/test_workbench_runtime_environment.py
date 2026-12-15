"""Workbench selects a usable nvm runtime without invoking model providers."""

import os
import unittest
from pathlib import Path

from tests.portable_temp import TemporaryDirectory
from alpha_research.integrations.model.providers.executable import resolve_cli_executable
from workbench.runtime_environment import latest_nvm_bin, workbench_environment


class WorkbenchRuntimeEnvironmentTests(unittest.TestCase):
    @staticmethod
    def _node(root, version, *, codex=False):
        directory = root / "versions" / "node" / version / "bin"
        directory.mkdir(parents=True)
        for name in ("node", "codex") if codex else ("node",):
            file = directory / name
            file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            file.chmod(0o755)
        return directory

    @unittest.skipIf(os.name == "nt", "native POSIX nvm executable fixture")
    def test_old_nvm_path_selects_newest_installed_node_and_codex(self):
        with TemporaryDirectory() as folder:
            root = Path(folder) / ".nvm"
            old = self._node(root, "v22.14.0")
            latest = self._node(root, "v26.7.0", codex=True)
            self._node(root, "v24.11.1", codex=True)
            environment = {"PATH": str(old) + os.pathsep + "/usr/bin"}
            updated, selected = workbench_environment(environment, home=Path(folder))
            self.assertEqual(selected, latest)
            self.assertEqual(updated["PATH"].split(os.pathsep)[0], str(latest))
            self.assertEqual(environment["PATH"].split(os.pathsep)[0], str(old))
            self.assertEqual(resolve_cli_executable("codex_cli", "codex", updated),
                             str(latest / "codex"))

    def test_missing_nvm_and_windows_leave_path_unchanged(self):
        with TemporaryDirectory() as folder:
            environment = {"PATH": "/usr/bin"}
            self.assertIsNone(latest_nvm_bin(environment, home=Path(folder)))
            self.assertEqual(workbench_environment(environment, home=Path(folder)),
                             (environment, None))
            root = Path(folder) / ".nvm"
            self._node(root, "v26.7.0", codex=True)
            self.assertEqual(workbench_environment(environment, home=Path(folder), windows=True),
                             (environment, None))

    def test_windows_uses_native_codex_without_rewriting_path(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self._node(root / ".nvm", "v26.7.0", codex=True)
            native = root / "codex.exe"
            native.touch()
            environment = {"PATH": str(root)}
            updated, selected = workbench_environment(environment, home=root, windows=True)
            self.assertIsNone(selected)
            self.assertEqual(updated, environment)
            self.assertIsNot(updated, environment)
            calls = []

            def which(name, *, path):
                calls.append((name, path))
                return str(native) if name == "codex.exe" else None

            self.assertEqual(
                resolve_cli_executable("codex_cli", "codex", updated,
                                       windows=True, which=which),
                str(native),
            )
            self.assertEqual(calls, [("codex.exe", str(root))])
