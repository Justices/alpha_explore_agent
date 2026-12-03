"""Adversarial offline model replay evidence-path trust boundary tests.

The manifest is never allowed to select which filesystem path is opened.
All fixtures are local, with no CLI, HTTP, SDK, or BRAIN calls.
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
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alpha_research.application.model_factory import build_model_invocations
from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.evidence import check_trusted_path


POLICY = {"max_calls": 5, "max_reported_tokens": 1000, "failover": "manual"}


@unittest.skipUnless(os.name == "nt", "Windows extended-length paths")
class WindowsResolvedPathTests(unittest.TestCase):
    def test_resolve_may_return_an_extended_prefix_for_the_same_path(self):
        for name, resolved_name in (
            (r"C:\pilot\index.json", r"\\?\C:\pilot\index.json"),
            (r"\\server\share\index.json", r"\\?\UNC\server\share\index.json"),
        ):
            with self.subTest(name=name):
                path = Path(name)
                with patch.object(
                    type(path), "resolve", return_value=Path(resolved_name)
                ):
                    self.assertEqual(check_trusted_path(path, label="index"), path)
                other = Path(resolved_name).with_name("different.json")
                with patch.object(type(path), "resolve", return_value=other):
                    with self.assertRaisesRegex(
                        ModelError, "escapes trusted evidence path"
                    ):
                        check_trusted_path(path, label="index")


class OfflineModel:
    config = {"provider": "mock"}

    def __init__(self):
        self.calls = 0

    def complete(self, invocation):
        task, context, thread_path = (
            invocation.task,
            invocation.context,
            invocation.thread_path,
        )
        self.calls += 1
        return ProviderResponse.create(
            {"accepted": True, "index": context["index"]},
            usage={"input_tokens": 5, "output_tokens": 3},
            model="fixture",
        )


class ReplayEvidencePathsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.batch = self.root / "batch"
        self.first = OfflineModel()
        recorder, recorder_identity = self.recorder(self.first)
        self.assertEqual(
            (
                _decision_result := recorder.invoke(
                    DecisionRequest.create(
                        "task", {"index": 1}, identity=recorder_identity
                    )
                )
            ).decision,
            {"accepted": True, "index": 1},
        )
        self.assertEqual(self.first.calls, 1)
        self.manifest_path = self.batch / "model_call_manifest.json"
        self.row = self.load_manifest()["calls"][0]

    def recorder(self, model=None):
        r = build_model_invocations(
            model or OfflineModel(), self.root, governance=POLICY
        )
        r_identity = DecisionIdentity.create(research_id="R1")
        r_identity = r.attach_batch(r_identity, self.batch)
        return r, r_identity

    def load_manifest(self):
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def edit_row(self, **fields):
        manifest = self.load_manifest()
        manifest["calls"][0].update(fields)
        self.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def replay_without_binding(self, model):
        # Binding may repair the manifest, which would hide adversarial input;
        # enter the provider-free replay path directly for each damage case.
        recorder = build_model_invocations(model, self.root, governance=POLICY)
        recorder_identity = DecisionIdentity.create(research_id="R1")
        recorder_identity = recorder_identity.for_batch(self.batch)
        return (
            _decision_result := recorder.invoke(
                DecisionRequest.create("task", {"index": 1}, identity=recorder_identity)
            )
        ).decision

    def test_every_manifest_evidence_path_is_pinned_before_opening(self):
        outside = self.root / "outside.json"
        outside.write_text('{"status": "ok"}', encoding="utf-8")
        for field in (
            "context_ref",
            "response_ref",
            "global_response_ref",
            "record_ref",
            "global_record_ref",
        ):
            with self.subTest(field=field):
                saved = self.manifest_path.read_bytes()
                try:
                    self.edit_row(**{field: str(outside)})
                    model = OfflineModel()
                    with self.assertRaisesRegex(ModelError, "trusted evidence path"):
                        self.replay_without_binding(model)
                    self.assertEqual(model.calls, 0)
                    self.assertEqual(self.first.calls, 1)
                finally:
                    self.manifest_path.write_bytes(saved)

    def test_relative_and_traversal_paths_rejected_even_if_file_exists(self):
        for forged in (
            "../outside.json",
            "model_calls/../outside.json",
            str(self.root / "outside.json"),
        ):
            with self.subTest(path=forged):
                original = self.manifest_path.read_bytes()
                try:
                    self.edit_row(global_record_ref=forged)
                    model = OfflineModel()
                    with self.assertRaisesRegex(ModelError, "trusted evidence path"):
                        self.replay_without_binding(model)
                    self.assertEqual(model.calls, 0)
                finally:
                    self.manifest_path.write_bytes(original)

    def test_forged_call_id_cannot_select_another_global_record(self):
        model = OfflineModel()
        self.edit_row(call_id="../outside")
        with self.assertRaisesRegex(ModelError, "invalid call entries"):
            self.replay_without_binding(model)
        self.assertEqual(model.calls, 0)

    def test_swapped_call_id_with_same_context_is_not_readable(self):
        model = OfflineModel()
        self.edit_row(call_id="f" * 32)
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            self.replay_without_binding(model)
        self.assertEqual(model.calls, 0)

    def test_symlinked_batch_response_cannot_escape_batch(self):
        target = self.root / "outside.json"
        target.write_text(
            Path(self.row["response_ref"]).read_text(encoding="utf-8"), encoding="utf-8"
        )
        copied = Path(self.row["response_ref"])
        copied.unlink()
        try:
            os.symlink(target, copied)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink unavailable on this runner: {exc}")
        model = OfflineModel()
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            self.replay_without_binding(model)
        self.assertEqual(model.calls, 0)

    def test_symlinked_global_audit_record_is_rejected(self):
        outside = self.root / "outside-record.json"
        audit = Path(self.row["global_record_ref"])
        outside.write_bytes(audit.read_bytes())
        audit.unlink()
        try:
            os.symlink(outside, audit)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink unavailable on this runner: {exc}")
        model = OfflineModel()
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            self.replay_without_binding(model)
        self.assertEqual(model.calls, 0)

    def test_symlinked_manifest_is_rejected_before_read(self):
        other = self.root / "outside-manifest.json"
        other.write_bytes(self.manifest_path.read_bytes())
        self.manifest_path.unlink()
        try:
            os.symlink(other, self.manifest_path)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink unavailable on this runner: {exc}")
        model = OfflineModel()
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            self.replay_without_binding(model)
        self.assertEqual(model.calls, 0)

    def test_tampered_original_input_blocks_verified_budget_replay(self):
        context_path = (
            self.root / "logs" / "model_calls" / (self.row["call_id"] + ".context.json")
        )
        context_path.write_text('{"index": 999}', encoding="utf-8")
        model = OfflineModel()
        with self.assertRaisesRegex(ModelError, "input checksum mismatch"):
            self.replay_without_binding(model)
        self.assertEqual(model.calls, 0)
        self.assertEqual(self.first.calls, 1)
        # Previously settled budget remains exactly one attempt. No replay
        # may silently amend its usage or issue a second reservation.
        self.assertEqual(self.recorder()[0].budget.status("R1")["attempts"], 1)

    def test_corrupt_input_cannot_settle_unresolved_original_budget(self):
        first, first_identity = self.recorder(OfflineModel())
        with patch.object(
            first.budget, "settle", side_effect=RuntimeError("before settlement")
        ):
            with self.assertRaisesRegex(RuntimeError, "before settlement"):
                (
                    _decision_result := first.invoke(
                        DecisionRequest.create(
                            "other_task", {"index": 2}, identity=first_identity
                        )
                    )
                ).decision
        rows = self.load_manifest()["calls"]
        second = next(row for row in rows if row["task"] == "other_task")
        context = (
            self.root / "logs" / "model_calls" / (second["call_id"] + ".context.json")
        )
        context.write_text('{"index": 999}', encoding="utf-8")
        model = OfflineModel()
        resumed = build_model_invocations(model, self.root, governance=POLICY)
        resumed_identity = DecisionIdentity.create(research_id="R1")
        resumed_identity = resumed_identity.for_batch(self.batch)
        with self.assertRaisesRegex(ModelError, "input checksum mismatch"):
            (
                _decision_result := resumed.invoke(
                    DecisionRequest.create(
                        "other_task", {"index": 2}, identity=resumed_identity
                    )
                )
            ).decision
        self.assertEqual(model.calls, 0)
        self.assertEqual(
            (
                resumed.budget.status("R1")["attempts"],
                resumed.budget.status("R1")["unresolved"],
            ),
            (2, 1),
        )

    def test_symlinked_global_context_rejected_before_budget_settlement(self):
        context = (
            self.root / "logs" / "model_calls" / (self.row["call_id"] + ".context.json")
        )
        outside = self.root / "external-context.json"
        outside.write_bytes(context.read_bytes())
        context.unlink()
        try:
            os.symlink(outside, context)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink unavailable on this runner: {exc}")
        model = OfflineModel()
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            self.replay_without_binding(model)
        self.assertEqual(model.calls, 0)

    def test_bogus_audit_internal_paths_rejected(self):
        record_path = Path(self.row["global_record_ref"])
        record = json.loads(record_path.read_text(encoding="utf-8"))
        for key in ("context_ref", "response_ref"):
            with self.subTest(field=key):
                original = record_path.read_bytes()
                try:
                    changed = dict(record)
                    changed[key] = str(self.root / "other.json")
                    record_path.write_text(json.dumps(changed), encoding="utf-8")
                    model = OfflineModel()
                    with self.assertRaisesRegex(ModelError, "audit identity mismatch"):
                        self.replay_without_binding(model)
                    self.assertEqual(model.calls, 0)
                finally:
                    record_path.write_bytes(original)

    def test_audit_session_id_different_from_manifest_blocks_recovery(self):
        record_path = Path(self.row["global_record_ref"])
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record["session_id"] = "a" * 32
        record_path.write_text(json.dumps(record), encoding="utf-8")
        model = OfflineModel()
        with self.assertRaisesRegex(ModelError, "audit identity mismatch"):
            self.replay_without_binding(model)
        self.assertEqual(model.calls, 0)

    def test_changed_task_or_context_digest_cannot_bypass_replay(self):
        # All paths remain canonical here. Without a cross-check against the
        # original audit, these edits make a recorded call look unrelated,
        # permitting a second paid request for the exact same input.
        for field, forged in (("task", "different_task"), ("context_sha256", "f" * 64)):
            with self.subTest(field=field):
                previous = self.manifest_path.read_bytes()
                try:
                    self.edit_row(**{field: forged})
                    model = OfflineModel()
                    with self.assertRaisesRegex(ModelError, "audit identity mismatch"):
                        self.replay_without_binding(model)
                    self.assertEqual(model.calls, 0)
                    self.assertEqual(
                        self.recorder()[0].budget.status("R1")["attempts"], 1
                    )
                finally:
                    self.manifest_path.write_bytes(previous)

    def test_poisoned_unrelated_row_blocks_new_task_before_provider(self):
        # Recovery cannot treat a manifest with forged, unrelated rows as an
        # empty manifest and authorize a new model operation.
        forged = dict(self.row)
        forged["call_id"] = "f" * 32
        forged["task"] = "nonmatching_task"
        forged["global_record_ref"] = str(self.root / "untrusted.json")
        manifest = self.load_manifest()
        manifest["calls"].append(forged)
        self.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        model = OfflineModel()
        resumed = build_model_invocations(model, self.root, governance=POLICY)
        resumed_identity = DecisionIdentity.create(research_id="R1")
        resumed_identity = resumed_identity.for_batch(self.batch)
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            (
                _decision_result := resumed.invoke(
                    DecisionRequest.create(
                        "new_task", {"index": 2}, identity=resumed_identity
                    )
                )
            ).decision
        self.assertEqual(model.calls, 0)
        self.assertEqual(resumed.budget.status("R1")["attempts"], 1)

    def test_nonmatching_forged_manifest_row_is_rejected_during_binding(self):
        # Another task's forged evidence must not poison the session index.
        previous = self.load_manifest()
        other = dict(previous["calls"][0])
        other["call_id"] = "f" * 32
        other["task"] = "other_task"
        other["global_record_ref"] = str(self.root / "outside.json")
        previous["calls"].append(other)
        self.manifest_path.write_text(json.dumps(previous), encoding="utf-8")
        model = OfflineModel()
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            self.recorder(model)
        self.assertEqual(model.calls, 0)

    def test_symlinked_manifest_is_rejected_during_batch_binding(self):
        outside = self.root / "external-manifest.json"
        outside.write_bytes(self.manifest_path.read_bytes())
        self.manifest_path.unlink()
        try:
            os.symlink(outside, self.manifest_path)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink unavailable on this runner: {exc}")
        model = OfflineModel()
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            self.recorder(model)
        self.assertEqual(model.calls, 0)

    def test_symlinked_session_index_is_rejected_during_batch_binding(self):
        session_id = self.row["session_id"]
        index_path = self.root / "logs" / "model_sessions" / (session_id + ".json")
        outside = self.root / "external-session.json"
        outside.write_bytes(index_path.read_bytes())
        index_path.unlink()
        try:
            os.symlink(outside, index_path)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink unavailable on this runner: {exc}")
        model = OfflineModel()
        recorder = build_model_invocations(model, self.root, governance=POLICY)
        recorder_identity = DecisionIdentity.create(session_id, research_id="R1")
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            recorder_identity = recorder.attach_batch(recorder_identity, self.batch)
        self.assertEqual(model.calls, 0)

    def test_symlinked_batch_evidence_directory_blocks_binding(self):
        folder = self.batch / "model_calls"
        external = self.root / "external-evidence"
        folder.rename(external)
        try:
            os.symlink(external, folder, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink unavailable on this runner: {exc}")
        model = OfflineModel()
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            self.recorder(model)
        self.assertEqual(model.calls, 0)

    def test_untrusted_global_calls_directory_blocks_new_intent(self):
        folder = self.root / "logs" / "model_calls"
        external = self.root / "external-calls"
        folder.rename(external)
        try:
            os.symlink(external, folder, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink unavailable on this runner: {exc}")
        model = OfflineModel()
        recorder = build_model_invocations(model, self.root, governance=POLICY)
        recorder_identity = DecisionIdentity.create(research_id="R1")
        with self.assertRaisesRegex(ModelError, "trusted evidence path"):
            (
                _decision_result := recorder.invoke(
                    DecisionRequest.create(
                        "different_task", {"index": 2}, identity=recorder_identity
                    )
                )
            ).decision
        self.assertEqual(model.calls, 0)
        self.assertEqual(recorder.budget.status("R1")["unresolved"], 1)

    def test_normal_verified_replay_returns_without_new_provider_call(self):
        model = OfflineModel()
        self.assertEqual(
            self.replay_without_binding(model), {"accepted": True, "index": 1}
        )
        self.assertEqual(model.calls, 0)


if __name__ == "__main__":
    unittest.main()
