"""P1-P4 offline orchestration contract and fault recovery tests."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.orchestration.control.task import STEPS
from alpha_research.orchestration.execution.offline import OfflineResearchAdapter


def fixtures(workflow):
    return {workflow + "." + step: {"step": step, "ok": True} for step in STEPS}


class FaultAdapter(OfflineResearchAdapter):
    def __init__(self, values, fail_step):
        super().__init__(values)
        self.fail_step = fail_step
        self.calls = []

    def run(self, workflow, step, request, checkpoints, context=None):
        self.calls.append(step)
        if step == self.fail_step:
            raise RuntimeError("injected failure")
        return super().run(workflow, step, request, checkpoints)


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_three_workflows_finish_with_independent_checkpoints(self):
        for workflow in ("regular", "super", "optimization"):
            with self.subTest(workflow=workflow):
                request = {"objective": "offline research"}
                if workflow == "optimization":
                    request["alpha_id"] = "SOURCE"
                runner = ControlTaskService(
                    self.root, adapter=OfflineResearchAdapter(fixtures(workflow)))
                task = runner.create(workflow, request)
                finished = runner.execute(task["task_id"])
                self.assertEqual(finished["status"], "COMPLETED")
                self.assertEqual(list(finished["checkpoints"]), list(STEPS))
                self.assertEqual(finished["budget"], {
                    "limit": 1, "reserved": 0, "used": 1})
                self.assertEqual(finished["result"]["qualification"]["step"], "qualify")
                self.assertEqual(runner.resume(task["task_id"]), finished)

    def test_unknown_execute_outcome_is_not_replayed(self):
        adapter = FaultAdapter(fixtures("super"), "execute")
        runner = ControlTaskService(self.root, adapter=adapter)
        task = runner.create("super", {"objective": "fault"})
        blocked = runner.execute(task["task_id"])
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertEqual(blocked["budget"]["reserved"], 1)
        self.assertEqual(adapter.calls, ["validate", "execute"])
        with self.assertRaises(ResearchControlError):
            runner.resume(task["task_id"])
        self.assertEqual(adapter.calls, ["validate", "execute"])
        with self.assertRaisesRegex(ResearchControlError, "receipt"):
            runner.reconcile(task["task_id"], "execute", {"receipt": "unverified"})
        self.assertEqual(adapter.calls, ["validate", "execute"])

    def test_non_execute_failure_is_fail_closed(self):
        adapter = FaultAdapter(fixtures("regular"), "qualify")
        runner = ControlTaskService(self.root, adapter=adapter)
        task = runner.create("regular", {"objective": "fault"})
        blocked = runner.execute(task["task_id"])
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertEqual(blocked["budget"]["used"], 1)
        with self.assertRaises(ResearchControlError):
            runner.resume(task["task_id"])
        with self.assertRaisesRegex(ResearchControlError, "receipt"):
            runner.reconcile(task["task_id"], "qualify", {"status": "EVIDENCE_PENDING"})
        self.assertEqual(runner.load(task["task_id"])["status"], "BLOCKED")

    def test_missing_fixture_blocks_without_platform_fallback(self):
        runner = ControlTaskService(self.root, adapter=OfflineResearchAdapter({}))
        task = runner.create("regular", {"objective": "no fixture"})
        self.assertEqual(runner.execute(task["task_id"])["status"], "BLOCKED")

    def test_no_adapter_never_runs(self):
        runner = ControlTaskService(self.root)
        task = runner.create("super", {"objective": "no live access"})
        with self.assertRaises(ResearchControlError):
            runner.execute(task["task_id"])
        self.assertEqual(runner.load(task["task_id"])["status"], "CREATED")

    def test_request_tampering_is_rejected(self):
        runner = ControlTaskService(self.root)
        task = runner.create("regular", {"objective": "original"})
        path = runner.tasks.path_for(task["task_id"])
        data = json.loads(path.read_text(encoding="utf-8"))
        data["request"]["objective"] = "tampered"
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ResearchControlError):
            runner.load(task["task_id"])

    def test_recovery_receipt_cannot_read_journal_outside_state_root(self):
        runner = ControlTaskService(
            self.root, adapter=FaultAdapter(fixtures("super"), "execute"))
        task_id = runner.create("super", {"objective": "offline recovery"})["task_id"]
        self.assertEqual(runner.execute(task_id)["status"], "BLOCKED")
        with tempfile.TemporaryDirectory() as outside:
            secret = Path(outside) / "private.json"
            secret.write_text('{"status":"COMPLETED"}', encoding="utf-8")
            receipt_path = (self.root / "state" / "research_v1_1" /
                            "recoveries" / "tasks" / f"{task_id}.json")
            receipt_path.parent.mkdir(parents=True, exist_ok=True)
            receipt_path.write_text(
                json.dumps({"recovery_journal_ref": str(secret)}), encoding="utf-8")
            digest = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
            original_read = Path.read_text

            def deny_external_read(path, *args, **kwargs):
                if Path(path).resolve() == secret.resolve():
                    raise AssertionError("external journal was read")
                return original_read(path, *args, **kwargs)

            with patch.object(Path, "read_text", deny_external_read):
                with self.assertRaisesRegex(ResearchControlError, "recovery root"):
                    runner.reconcile(task_id, "execute", {},
                                     receipt_ref=str(receipt_path),
                                     receipt_sha256=digest,)
            self.assertEqual(runner.load(task_id)["status"], "BLOCKED")

    def test_recovery_receipt_rejects_invalid_journal_refs(self):
        runner = ControlTaskService(
            self.root, adapter=FaultAdapter(fixtures("super"), "execute"))
        task_id = runner.create("super", {"objective": "invalid receipt"})["task_id"]
        self.assertEqual(runner.execute(task_id)["status"], "BLOCKED")
        receipt_path = (self.root / "state" / "research_v1_1" /
                        "recoveries" / "tasks" / f"{task_id}.json")
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        for invalid in (None, [], {}, ""):
            with self.subTest(invalid=invalid):
                receipt_path.write_text(
                    json.dumps({"recovery_journal_ref": invalid}), encoding="utf-8")
                digest = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
                with self.assertRaisesRegex(ResearchControlError, "reference is invalid"):
                    runner.reconcile(task_id, "execute", {},
                                     receipt_ref=str(receipt_path),
                                     receipt_sha256=digest,)
        self.assertEqual(runner.load(task_id)["status"], "BLOCKED")

    def test_invalid_workflow_and_missing_source(self):
        runner = ControlTaskService(self.root)
        with self.assertRaises(ResearchControlError):
            runner.create("other", {"objective": "x"})
        with self.assertRaises(ResearchControlError):
            runner.create("optimization", {"objective": "x"})


if __name__ == "__main__":
    unittest.main()
