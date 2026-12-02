"""Offline regression for Windows-style mixed encoding on child pipes."""

from workbench.api.requests import read_status
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from alpha_research.state.launch_lifecycle import LAUNCH_ID_ENV, LAUNCH_ROOT_ENV
from workbench.process.child import StatusReadError, agent_env, read_agent_status
from workbench.tasks.manager import ResearchTaskManager


class StatusTransportTests(unittest.TestCase):
    def test_real_child_chinese_json_and_non_utf8_stderr(self):
        # Force an actual subprocess with invalid UTF-8 stderr; status JSON is
        # valid, and diagnostic bytes must not break the status pipe reader.
        script = (
            "import json, os, sys; "
            "sys.stdout.write(json.dumps({'status': '\\u7814\\u7a76'}, ensure_ascii=False)); "
            "sys.stdout.flush(); os.write(2, bytes([0xbb, 0xff]))"
        )
        with patch("workbench.process.child.agent_command", return_value=[sys.executable, "-c", script]):
            self.assertEqual(read_agent_status([], cwd=Path.cwd()), {"status": "\u7814\u7a76"})

    def test_real_child_invalid_stdout_is_controlled_error(self):
        with patch("workbench.process.child.agent_command",
                   return_value=[sys.executable, "-c", "import os; os.write(1, bytes([0xbb]))"]):
            with self.assertRaisesRegex(StatusReadError, "UTF-8 JSON"):
                read_agent_status([], cwd=Path.cwd())

    def test_invalid_payloads_and_missing_stdout(self):
        for payload in (None, b"", b" ", b"null", b"[]", b"{", b"\xbb"):
            with self.subTest(payload=payload), patch("workbench.process.child.subprocess.run",
                return_value=subprocess.CompletedProcess([], 0, payload, b"")) as run:
                with self.assertRaises(StatusReadError):
                    read_agent_status([], cwd=Path.cwd())
                kwargs = run.call_args.kwargs
                self.assertNotIn("encoding", kwargs)
                self.assertNotIn("text", kwargs)
                self.assertEqual(kwargs["env"]["PYTHONIOENCODING"], "utf-8:strict")
                self.assertEqual(kwargs["env"]["PYTHONUTF8"], "1")

    def test_parent_environment_is_not_inherited_as_launch(self):
        with patch.dict(os.environ, {LAUNCH_ID_ENV: "old", LAUNCH_ROOT_ENV: "old",
                                    "PYTHONIOENCODING": "gbk", "PYTHONUTF8": "0"}):
            env = agent_env()
        self.assertNotIn(LAUNCH_ID_ENV, env)
        self.assertNotIn(LAUNCH_ROOT_ENV, env)
        self.assertEqual(env["PYTHONIOENCODING"], "utf-8:strict")
        self.assertEqual(env["PYTHONUTF8"], "1")

    def test_timeout_and_failed_exit_do_not_expose_raw_diagnostics(self):
        for failure in (subprocess.TimeoutExpired(["status"], 20, stderr=b"secret"),
                        subprocess.CalledProcessError(2, ["status"], stderr=b"secret"),
                        OSError("secret")):
            with patch("workbench.process.child.subprocess.run", side_effect=failure):
                with self.assertRaises(StatusReadError) as ctx:
                    read_agent_status([], cwd=Path.cwd())
                self.assertNotIn("secret", str(ctx.exception))

    def test_both_workbench_status_entrypoints_use_shared_transport(self):
        payload = {"status": "ok", "name": "\u7814\u7a76"}
        output = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        with TemporaryDirectory() as directory:
            manager = object.__new__(ResearchTaskManager)
            manager.root = Path(directory)
            manager.project = Path.cwd()
            task = "a" * 32
            workspace = manager._workspace(task)
            workspace.mkdir(parents=True)
            (workspace.parent / "task.json").write_text(json.dumps({"task_id": task}), encoding="utf-8")
            with patch("workbench.process.child.subprocess.run",
                       return_value=subprocess.CompletedProcess([], 0, output, b"")):
                self.assertEqual(read_status([]), payload)
                self.assertEqual(manager.status(task), payload)


if __name__ == "__main__":
    unittest.main()
