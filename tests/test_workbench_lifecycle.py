from alpha_research.orchestration.tasks.launch_repository import LaunchRepository
from alpha_research.orchestration.recovery.intent_path import recovery_intent_path

"""Offline subprocess and restart contracts; no BRAIN or provider calls."""

import json
import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
import subprocess
import sys
import tempfile
import time
import unittest

from alpha_research.state.launch_lifecycle import (
    LAUNCH_ID_ENV,
    LAUNCH_ROOT_ENV,
    PROTOCOL,
    lifecycle_paths,
    read_receipt,
)
from alpha_research.simulation.evidence_scan import inspect_local_platform_evidence


class WorkbenchChildLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.log_dir = self.root / "state" / "logs" / "workbench"
        self.launch_id = "a" * 32
        self.manifest, self.receipt, self.lease = lifecycle_paths(
            self.log_dir, self.launch_id
        )
        self.release = self.root / "release"
        LaunchRepository(self.log_dir).save(
            self.launch_id,
            {
                "status": "running",
                "workflow": "regular",
                "lifecycle_protocol": PROTOCOL,
                "models": {
                    "lead": "glm",
                    "executor": "kimi",
                    "profile_sha256": "a" * 64,
                },
            },
        )

    def start_child(self):
        code = """
import json, sys, time
from pathlib import Path
from alpha_research.state.launch_lifecycle import run_child
def fixture_main():
    release = Path(sys.argv[-1])
    deadline = time.monotonic() + 10
    while not release.exists():
        if time.monotonic() >= deadline:
            return 2
        time.sleep(0.02)
    print(json.dumps({"status":"budget_complete", "campaign_id":"b"*32}))
    return 0
raise SystemExit(run_child(fixture_main))
"""
        child = subprocess.Popen(
            [
                sys.executable,
                "-c",
                code,
                "--state-root",
                str(self.root),
                str(self.release),
            ],
            cwd=PROJECT,
            env={
                **os.environ,
                LAUNCH_ID_ENV: self.launch_id,
                LAUNCH_ROOT_ENV: str(self.root),
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.cleanup_child, child)
        deadline = time.monotonic() + 5
        while not self.receipt.is_file() and time.monotonic() < deadline:
            if child.poll() is not None:
                self.fail("fixture child exited before publishing lifecycle receipt")
            time.sleep(0.02)
        self.assertTrue(self.receipt.is_file())
        return child

    @staticmethod
    def cleanup_child(child):
        if child.poll() is None:
            child.kill()
            child.communicate(timeout=5)
        for stream in (child.stdout, child.stderr):
            if stream is not None:
                stream.close()

    def finish_child(self, child):
        self.release.touch()
        stdout, stderr = child.communicate(timeout=5)
        self.assertEqual(child.returncode, 0, stderr)
        self.assertEqual(json.loads(stdout)["status"], "budget_complete")

    def test_reconnect_live_child_and_restore_result_without_relaunch(self):
        child = self.start_child()
        live = LaunchRepository(self.log_dir).current()
        self.assertEqual(live["status"], "running")
        self.assertTrue(live["old_process_may_be_running"])
        self.assertEqual(live["child_pid"], child.pid)
        self.assertEqual(live["process_state"], "LIVE_LEASE")
        self.finish_child(child)
        restored = LaunchRepository(self.log_dir).current()
        self.assertEqual(restored["status"], "exited")
        self.assertEqual(restored["process_state"], "EXIT_VERIFIED")
        self.assertEqual(restored["platform_state"], "NOT_VERIFIED")
        self.assertTrue(restored["local_exit_verified"])
        self.assertEqual(restored["campaign_id"], "b" * 32)
        self.assertFalse((self.log_dir / (("b" * 32) + ".models.json")).exists())

    def test_hard_kill_never_becomes_completed_exit(self):
        child = self.start_child()
        child.kill()
        child.communicate(timeout=5)
        restored = LaunchRepository(self.log_dir).current()
        self.assertEqual(restored["status"], "execution_unknown")
        self.assertEqual(restored["process_state"], "LEASE_RELEASED_NO_EXIT_RECEIPT")
        self.assertEqual(
            read_receipt(self.receipt, self.launch_id)["status"], "running"
        )

    def test_terminal_receipt_corruption_is_blocked(self):
        child = self.start_child()
        self.finish_child(child)
        record = json.loads(self.receipt.read_text(encoding="utf-8"))
        record["pid"] += 1
        self.receipt.write_text(json.dumps(record), encoding="utf-8")
        restored = LaunchRepository(self.log_dir).current()
        self.assertEqual(restored["status"], "execution_unknown")
        self.assertEqual(restored["process_state"], "EVIDENCE_INVALID")

    def test_terminal_child_with_pending_simulation_requires_reconciliation(self):
        child = self.start_child()
        path = self.root / "runs" / "USA" / "batch" / "simulation_intent.json"
        path.parent.mkdir(parents=True)
        path.write_text('{"status":"POSTING"}', encoding="utf-8")
        self.finish_child(child)
        restored = LaunchRepository(self.log_dir).current()
        self.assertEqual(restored["status"], "exited")
        self.assertEqual(restored["process_state"], "EXIT_VERIFIED")
        self.assertEqual(restored["platform_state"], "LOCAL_PENDING_INTENTS")
        self.assertEqual(restored["platform_pending_count"], 1)
        self.assertTrue(restored["platform_scan_complete"])

    def test_runner_post_without_matching_complete_progress_is_pending(self):
        folder = (
            self.root
            / "state"
            / "platform"
            / "cases"
            / "case"
            / "sessions"
            / "run"
            / "batches"
        )
        folder.mkdir(parents=True)
        marker = folder / "batch.post_started.json"
        progress = folder / "batch.progress.json"
        marker.write_text('{"request_sha256":"request"}', encoding="utf-8")
        pending = inspect_local_platform_evidence(self.root)
        self.assertEqual(pending["platform_pending_count"], 1)
        self.assertEqual(
            pending["platform_pending_refs"][0]["status"], "RUNNER_POST_UNRESOLVED"
        )
        progress.write_text(
            '{"status":"COMPLETE","request_sha256":"different"}', encoding="utf-8"
        )
        self.assertEqual(
            inspect_local_platform_evidence(self.root)["platform_pending_count"], 1
        )
        progress.write_text(
            '{"status":"COMPLETE","request_sha256":"request"}', encoding="utf-8"
        )
        self.assertEqual(
            inspect_local_platform_evidence(self.root)["platform_pending_count"], 0
        )

    def test_no_pending_local_evidence_is_not_platform_confirmation(self):
        evidence = inspect_local_platform_evidence(self.root)
        self.assertEqual(evidence["platform_state"], "NOT_VERIFIED")
        self.assertEqual(evidence["platform_pending_count"], 0)
        self.assertTrue(evidence["platform_scan_complete"])

    def test_unreadable_intent_and_bounded_scan_never_assert_complete(self):
        path = self.root / "runs" / "batch" / "simulation_intent.json"
        path.parent.mkdir(parents=True)
        path.write_text("{", encoding="utf-8")
        evidence = inspect_local_platform_evidence(self.root)
        self.assertFalse(evidence["platform_scan_complete"])
        self.assertEqual(evidence["platform_unreadable_intents"], 1)
        self.assertFalse(
            inspect_local_platform_evidence(self.root, max_files=0)[
                "platform_scan_complete"
            ]
        )


if __name__ == "__main__":
    unittest.main()
