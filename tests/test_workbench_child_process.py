"""Existing child transport cases use sealed process evidence and shared queries."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from alpha_research.state.launch_lifecycle import (
    LAUNCH_ID_ENV,
    LAUNCH_ROOT_ENV,
    PROTOCOL,
    project_outcome,
)
from alpha_research.integrations.process.transport import agent_env, agent_command
from alpha_research.integrations.process.observation import ProcessObserver
from alpha_research.integrations.process.launcher import SubprocessLauncher
from alpha_research.orchestration.tasks.launch_repository import LaunchRepository
from alpha_research.orchestration.tasks.contracts import AdmittedExecution, LaunchSpec
from alpha_research.application.queries.service import QueryService
from alpha_research.orchestration.tasks.repository import TaskRepository
from workbench.application.workspace import WorkbenchWorkspace


class StatusTransportTests(unittest.TestCase):
    def test_real_child_chinese_json_and_non_utf8_stderr(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            launch_id = "a" * 32
            LaunchRepository(root / "state/logs/workbench").save(
                launch_id,
                {
                    "status": "running",
                    "workflow": "regular",
                    "lifecycle_protocol": PROTOCOL,
                },
            )
            script = (
                "import json, os; from alpha_research.state.launch_lifecycle import run_child; "
                "run_child(lambda: (os.write(2, bytes([0xbb,0xff])), "
                "print(json.dumps({'status':'研究','campaign_id':'研究'})), 0)[-1])"
            )
            subprocess.run(
                [sys.executable, "-X", "utf8", "-c", script, "--state-root", str(root)],
                env={
                    **agent_env(),
                    LAUNCH_ID_ENV: launch_id,
                    LAUNCH_ROOT_ENV: str(root),
                },
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
            )
            observed = ProcessObserver().inspect(root, launch_id, workflow="regular")
            self.assertTrue(observed["local_exit_verified"])
            self.assertEqual(observed["outcome"]["campaign_id"], "研究")

    def test_real_child_invalid_stdout_is_controlled_error(self):
        result = subprocess.run(
            [sys.executable, "-c", "import os; os.write(1, bytes([0xbb]))"],
            capture_output=True,
            check=True,
        )
        outcome = project_outcome(
            0, result.stdout.decode("utf-8", errors="replace"), "regular", Path.cwd()
        )
        self.assertEqual(outcome["status"], "failed")
        self.assertEqual(outcome["result_status"], "process_result_unreadable")

    def test_invalid_payloads_and_missing_stdout(self):
        for payload in (None, "", " ", "null", "[]", "{", "\ufffd"):
            with self.subTest(payload=payload):
                outcome = project_outcome(0, payload, "regular", Path.cwd())
                self.assertEqual(outcome["status"], "failed")
                self.assertNotIn("outcome", outcome)
                self.assertEqual(
                    agent_command([], ["status"])[1:4], ["-X", "utf8", "-B"]
                )

    def test_parent_environment_is_not_inherited_as_launch(self):
        with patch.dict(
            os.environ,
            {
                LAUNCH_ID_ENV: "old",
                LAUNCH_ROOT_ENV: "old",
                "PYTHONIOENCODING": "gbk",
                "PYTHONUTF8": "0",
            },
        ):
            env = agent_env()
        self.assertNotIn(LAUNCH_ID_ENV, env)
        self.assertNotIn(LAUNCH_ROOT_ENV, env)
        self.assertEqual(env["PYTHONIOENCODING"], "utf-8:strict")
        self.assertEqual(env["PYTHONUTF8"], "1")

    def test_timeout_and_failed_exit_do_not_expose_raw_diagnostics(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            binding = AdmittedExecution("a" * 32, "b" * 32, "runtime", root, root, 1)
            spec = LaunchSpec(binding, "super", ("run-super",), "null")
            launcher = SubprocessLauncher(
                project=Path.cwd(), tasks=SimpleNamespace(arguments=lambda _: [])
            )
            for failure in (
                subprocess.TimeoutExpired(["child"], 20, stderr=b"secret"),
                subprocess.CalledProcessError(2, ["child"], stderr=b"secret"),
                OSError("secret"),
            ):
                with patch(
                    "alpha_research.integrations.process.launcher.subprocess.run",
                    side_effect=failure,
                ):
                    evidence = launcher.run(spec)
                    self.assertIsNone(evidence.receipt_json)
                    self.assertNotIn("secret", repr(evidence))

    def test_both_workbench_status_entrypoints_use_shared_transport(self):
        payload = {"status": "ok", "name": "研究"}
        with TemporaryDirectory() as directory:
            tasks = TaskRepository(directory)
            queries = QueryService(root=directory, tasks=tasks)
            task = "a" * 32
            tasks.workspace(task).mkdir(parents=True)
            tasks.save({"task_id": task})
            workspace = WorkbenchWorkspace(
                root=directory, arguments=(), project=Path.cwd()
            )
            with patch.object(QueryService, "research", return_value=payload):
                self.assertEqual(workspace.queries().research(), payload)
                self.assertEqual(queries.task(task), payload)


if __name__ == "__main__":
    unittest.main()
