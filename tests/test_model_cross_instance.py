"""Cross-recorder and cross-process model-call exclusivity tests.

Every backend is an in-memory offline fixture. No BRAIN or remote provider
is ever contacted. Both research and batch identities must remain durable.
"""

from alpha_research.agents.decisions import (
    DecisionIdentity,
    DecisionRequest,
    DecisionResult,
)
from alpha_research.agents.model_contracts import (
    ProviderRequest,
    ProviderResponse,
    ProviderReceipt,
)
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from alpha_research.application.model_factory import build_model_invocations
from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.journal import ModelCallJournal
from alpha_research.state.writer_lock import SingleWriterLock


class LocalModel:
    config = {"provider": "mock"}

    def __init__(self, *, entered=None, release=None, abort=False):
        self.calls = 0
        self.entered = entered
        self.release = release
        self.abort = abort

    def complete(self, invocation):
        task, context, thread_path = (
            invocation.task,
            invocation.context,
            invocation.thread_path,
        )
        self.calls += 1
        if self.entered is not None:
            self.entered.set()
        if self.release is not None and not self.release.wait(8):
            raise AssertionError("test model was not released")
        if self.abort:
            raise KeyboardInterrupt("synthetic process termination")
        return ProviderResponse.create(
            {"task": task, "seq": context["seq"]},
            usage={"input_tokens": 2, "output_tokens": 1},
            model="offline-fixture",
        )


def recorder(root, research_id, batch, model):
    item = build_model_invocations(model, root)
    item_identity = DecisionIdentity.create(research_id=research_id)
    item_identity = item.attach_batch(item_identity, batch)
    return item, item_identity


class CrossInstanceModelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_same_batch_contender_cannot_issue_duplicate_call(self):
        entered, release = threading.Event(), threading.Event()
        batch = self.root / "shared-batch"
        model1, model2 = LocalModel(entered=entered, release=release), LocalModel()
        first, first_identity = recorder(self.root, "R1", batch, model1)
        other, other_identity = recorder(self.root, "R1", batch, model2)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                first.invoke,
                DecisionRequest.create("task", {"seq": 1}, identity=first_identity),
            )
            self.assertTrue(entered.wait(5))
            try:
                with self.assertRaisesRegex(ModelError, "another model call is active"):
                    (
                        _decision_result := other.invoke(
                            DecisionRequest.create(
                                "task", {"seq": 1}, identity=other_identity
                            )
                        )
                    ).decision
                self.assertEqual(model2.calls, 0)
            finally:
                release.set()
            expected = pending.result(timeout=12).decision
        self.assertEqual(
            (
                _decision_result := other.invoke(
                    DecisionRequest.create("task", {"seq": 1}, identity=other_identity)
                )
            ).decision,
            expected,
        )
        self.assertEqual((model1.calls, model2.calls), (1, 0))
        manifest = json.loads(
            (batch / "model_call_manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(manifest["calls"]), 1)
        self.assertEqual(
            len(list((self.root / "logs" / "model_calls").glob("*.record.json"))), 1
        )

    def test_same_research_id_across_different_batches_is_serialized(self):
        entered, release = threading.Event(), threading.Event()
        model1, model2 = LocalModel(entered=entered, release=release), LocalModel()
        first, first_identity = recorder(
            self.root, "same-research", self.root / "batch-a", model1
        )
        other, other_identity = recorder(
            self.root, "same-research", self.root / "batch-b", model2
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                first.invoke,
                DecisionRequest.create("task", {"seq": 1}, identity=first_identity),
            )
            self.assertTrue(entered.wait(5))
            try:
                with self.assertRaisesRegex(ModelError, "another model call is active"):
                    (
                        _decision_result := other.invoke(
                            DecisionRequest.create(
                                "task", {"seq": 2}, identity=other_identity
                            )
                        )
                    ).decision
                self.assertEqual(model2.calls, 0)
            finally:
                release.set()
            pending.result(timeout=12)
        self.assertEqual(
            (
                _decision_result := other.invoke(
                    DecisionRequest.create("task", {"seq": 2}, identity=other_identity)
                )
            ).decision,
            {"task": "task", "seq": 2},
        )
        self.assertEqual((model1.calls, model2.calls), (1, 1))

    def test_different_research_ids_cannot_adopt_shared_batch_receipt(self):
        batch = self.root / "shared-batch"
        first_model, second_model = LocalModel(), LocalModel()
        first, first_identity = recorder(self.root, "R1", batch, first_model)
        second, second_identity = recorder(self.root, "R2", batch, second_model)
        (
            _decision_result := first.invoke(
                DecisionRequest.create("task", {"seq": 1}, identity=first_identity)
            )
        ).decision
        with self.assertRaisesRegex(ModelError, "audit identity mismatch"):
            (
                _decision_result := second.invoke(
                    DecisionRequest.create("task", {"seq": 1}, identity=second_identity)
                )
            ).decision
        self.assertEqual((first_model.calls, second_model.calls), (1, 0))

    def test_two_independent_researches_and_batches_can_run_concurrently(self):
        barrier = threading.Barrier(2, timeout=8)

        class ParallelModel(LocalModel):
            def complete(self, invocation):
                task, context, thread_path = (
                    invocation.task,
                    invocation.context,
                    invocation.thread_path,
                )
                barrier.wait()
                return super().complete(invocation)

        a, a_identity = recorder(
            self.root, "RA", self.root / "batch-a", ParallelModel()
        )
        b, b_identity = recorder(
            self.root, "RB", self.root / "batch-b", ParallelModel()
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            fa = pool.submit(
                a.invoke,
                DecisionRequest.create("task", {"seq": 1}, identity=a_identity),
            )
            fb = pool.submit(
                b.invoke,
                DecisionRequest.create("task", {"seq": 2}, identity=b_identity),
            )
            self.assertEqual(fa.result(timeout=12).decision["seq"], 1)
            self.assertEqual(fb.result(timeout=12).decision["seq"], 2)

    def test_two_recorder_sessions_append_without_losing_batch_rows(self):
        batch = self.root / "shared-batch"
        first, first_identity = recorder(self.root, "R1", batch, LocalModel())
        second, second_identity = recorder(self.root, "R2", batch, LocalModel())
        self.assertEqual(
            (
                _decision_result := first.invoke(
                    DecisionRequest.create("first", {"seq": 1}, identity=first_identity)
                )
            ).decision["seq"],
            1,
        )
        self.assertEqual(
            (
                _decision_result := second.invoke(
                    DecisionRequest.create(
                        "second", {"seq": 2}, identity=second_identity
                    )
                )
            ).decision["seq"],
            2,
        )
        manifest = json.loads(
            (batch / "model_call_manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual({r["task"] for r in manifest["calls"]}, {"first", "second"})
        self.assertEqual(len(set(r["call_id"] for r in manifest["calls"])), 2)
        self.assertEqual(len(manifest["session_ids"]), 2)
        for session_id in manifest["session_ids"]:
            session = json.loads(
                (
                    self.root / "logs" / "model_sessions" / f"{session_id}.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(len(session["call_ids"]), 1)

    def test_batch_binding_fails_cleanly_while_call_is_in_flight(self):
        entered, release = threading.Event(), threading.Event()
        batch = self.root / "shared-batch"
        first, first_identity = recorder(
            self.root, "R1", batch, LocalModel(entered=entered, release=release)
        )
        second = build_model_invocations(LocalModel(), self.root)
        second_identity = DecisionIdentity.create(research_id="R2")
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                first.invoke,
                DecisionRequest.create("task", {"seq": 1}, identity=first_identity),
            )
            self.assertTrue(entered.wait(5))
            try:
                with self.assertRaisesRegex(ModelError, "another model call is active"):
                    second_identity = second.attach_batch(second_identity, batch)
                self.assertIsNone(second_identity.batch_dir)
            finally:
                release.set()
            pending.result(timeout=12)

    def test_manifest_read_merge_write_lock_rejects_competing_writer(self):
        batch = self.root / "batch"
        item, item_identity = recorder(self.root, "R1", batch, LocalModel())
        path = batch / "model_call_manifest.lock"
        before = (batch / "model_call_manifest.json").read_bytes()
        with SingleWriterLock(path):
            with self.assertRaisesRegex(ModelError, "another writer is updating"):
                item.journal.sync_batch_calls(
                    [],
                    batch_dir=batch,
                    session_id=item_identity.session_id,
                    research_id=item_identity.research_id,
                )
        self.assertEqual((batch / "model_call_manifest.json").read_bytes(), before)

    def test_interrupted_model_call_is_not_retried_by_another_recorder(self):
        batch = self.root / "batch"
        first_model = LocalModel(abort=True)
        first, first_identity = recorder(self.root, "R1", batch, first_model)
        with self.assertRaisesRegex(KeyboardInterrupt, "synthetic process termination"):
            (
                _decision_result := first.invoke(
                    DecisionRequest.create("task", {"seq": 1}, identity=first_identity)
                )
            ).decision
        model = LocalModel()
        recovered, recovered_identity = recorder(self.root, "R1", batch, model)
        with self.assertRaisesRegex(ModelError, "retry blocked"):
            (
                _decision_result := recovered.invoke(
                    DecisionRequest.create(
                        "task", {"seq": 1}, identity=recovered_identity
                    )
                )
            ).decision
        self.assertEqual((first_model.calls, model.calls), (1, 0))
        (record,) = (self.root / "logs" / "model_calls").glob("*.record.json")
        self.assertEqual(
            json.loads(record.read_text(encoding="utf-8"))["status"], "in_flight"
        )

    def test_short_global_audit_append_waits_for_lock_and_writes_once(self):
        journal = ModelCallJournal(self.root)
        held = journal.logs_root / "model_log.lock"
        entered, finished = threading.Event(), threading.Event()
        failures = []

        def append():
            entered.set()
            try:
                journal.append_event({"call_id": "C1", "status": "ok"})
            except Exception as exc:
                failures.append(exc)
            finally:
                finished.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with SingleWriterLock(held):
                pending = pool.submit(append)
                self.assertTrue(entered.wait(5))
                time.sleep(0.05)
                self.assertFalse(finished.is_set())
            pending.result(timeout=10)
        self.assertEqual(failures, [])
        lines = journal.log_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["call_id"], "C1")

    def test_crash_during_response_copy_leaves_no_partial_final_file(self):
        batch = self.root / "batch"
        first_model = LocalModel()
        first, first_identity = recorder(self.root, "R1", batch, first_model)
        original = shutil.copyfileobj

        def interrupt(source, destination, *args, **kwargs):
            # POSIX dir_fd streams expose a numeric .name, not a path.
            # Only the sealed response copy contains this marker.
            evidence = source.read()
            source.seek(0)
            if b'"state_sha256"' in evidence:
                destination.write(b'{"status":')
                destination.flush()
                raise RuntimeError("synthetic crash halfway through batch copy")
            return original(source, destination, *args, **kwargs)

        with patch(
            "alpha_research.integrations.model.journal.shutil.copyfileobj",
            side_effect=interrupt,
        ):
            with self.assertRaisesRegex(RuntimeError, "halfway"):
                (
                    _decision_result := first.invoke(
                        DecisionRequest.create(
                            "task", {"seq": 1}, identity=first_identity
                        )
                    )
                ).decision
        self.assertEqual(first_model.calls, 1)
        manifest = json.loads(
            (batch / "model_call_manifest.json").read_text(encoding="utf-8")
        )["calls"][0]
        self.assertIsNone(manifest["response_sha256"])
        self.assertFalse(Path(manifest["response_ref"]).exists())
        self.assertFalse(list((batch / "model_calls").glob("*.tmp-*")))
        self.assertTrue(Path(manifest["global_response_ref"]).exists())

        resumed_model = LocalModel()
        second, second_identity = recorder(self.root, "R1", batch, resumed_model)
        self.assertEqual(
            (
                _decision_result := second.invoke(
                    DecisionRequest.create("task", {"seq": 1}, identity=second_identity)
                )
            ).decision,
            {"task": "task", "seq": 1},
        )
        self.assertEqual(resumed_model.calls, 0)

    def test_subprocess_recognizes_batch_lock_across_process_boundary(self):
        batch = self.root / "batch"
        recorder(self.root, "R1", batch, LocalModel())
        path = batch / "model_call.invoke.lock"
        code = (
            "import sys\n"
            "from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError\n"
            "try:\n"
            "    with SingleWriterLock(sys.argv[1]):\n"
            "        print('ACQUIRED')\n"
            "except WriterLockError:\n"
            "    print('BUSY')\n"
        )

        def check():
            return subprocess.run(
                [sys.executable, "-c", code, str(path)],
                cwd=Path(__file__).resolve().parent.parent,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            ).stdout.strip()

        with SingleWriterLock(path):
            self.assertEqual(check(), "BUSY")
        self.assertEqual(check(), "ACQUIRED")


if __name__ == "__main__":
    unittest.main()
