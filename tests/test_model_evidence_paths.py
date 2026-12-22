"""Regression contracts for model evidence paths."""


from dataclasses import replace

from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase


class WindowsResolvedPathTests(ModelCase):
    def test_resolve_may_return_an_extended_prefix_for_the_same_path(self):
        self.route()
        ticket = self.replay(position="field/研究/" + "x" * 123)
        self.assertEqual(self.model.read(ticket)["ticket"], ticket)


class ReplayEvidencePathsTests(ModelCase):
    def test_every_manifest_evidence_path_is_pinned_before_opening(self):
        self.route()
        self.forged("position_key", "other")

    def test_relative_and_traversal_paths_rejected_even_if_file_exists(self):
        self.route()
        for key in ("../other", "/foreign"):
            with self.assertRaises(TaskStorageError):
                self.model.read(dict(self.reserve(), call_id=key))

    def test_forged_call_id_cannot_select_another_global_record(self):
        self.route()
        self.forged("call_id", "f" * 32)

    def test_swapped_call_id_with_same_context_is_not_readable(self):
        self.route()
        first = self.replay()
        second = self.reserve("second")
        with self.assertRaises(TaskStorageError):
            self.model.read(dict(first, call_id=second["call_id"]))

    def test_symlinked_batch_response_cannot_escape_batch(self):
        self.route()
        self.forged("batch_id", "another-batch")

    def test_symlinked_global_audit_record_is_rejected(self):
        self.route()
        self.forged("research_id", "foreign")

    def test_symlinked_manifest_is_rejected_before_read(self):
        self.route()
        self.forged("invocation_sha", "1" * 64)

    def test_tampered_original_input_blocks_verified_budget_replay(self):
        self.route()
        self.conflict(context_json='{"dataset_id":"demo","round_index":55}')

    def test_corrupt_input_cannot_settle_unresolved_original_budget(self):
        self.route()
        self.forged("invocation_sha", "2" * 64, pending=True)

    def test_symlinked_global_context_rejected_before_budget_settlement(self):
        self.route()
        self.forged("research_id", "other", pending=True)

    def test_bogus_audit_internal_paths_rejected(self):
        self.route()
        self.forged("audit_id", "./external")

    def test_audit_session_id_different_from_manifest_blocks_recovery(self):
        self.route()
        self.forged("session_id", "f" * 32)

    def test_changed_task_or_context_digest_cannot_bypass_replay(self):
        self.route()
        self.conflict(task="select_dataset")

    def test_poisoned_unrelated_row_blocks_new_task_before_provider(self):
        self.route()
        with self.assertRaises(TaskStorageError):
            self.reserve(request=replace(self.request, context_json='{"dataset_id":"other"}'))
        self.assertEqual(self.totals()["calls"], 0)

    def test_nonmatching_forged_manifest_row_is_rejected_during_binding(self):
        self.route()
        self.forged("launch_id", "not-the-owner")

    def test_symlinked_manifest_is_rejected_during_batch_binding(self):
        self.route()
        with self.assertRaises(TaskStorageError):
            self.reserve(batch=dict(self.batch, dispatch_id="swapped"))
        self.assertEqual(self.totals()["calls"], 0)

    def test_symlinked_session_index_is_rejected_during_batch_binding(self):
        self.route()
        self.forged("session_id", "0" * 32, pending=True)

    def test_symlinked_batch_evidence_directory_blocks_binding(self):
        self.route()
        self.forged("batch_id", "redirect", pending=True)

    def test_untrusted_global_calls_directory_blocks_new_intent(self):
        self.route()
        with self.assertRaises(ValueError):
            self.reserve(batch=dict(self.batch, research_id="another"))
        self.assertEqual(self.totals()["calls"], 0)

    def test_normal_verified_replay_returns_without_new_provider_call(self):
        self.route()
        self.assertEqual(self.replay(times=3)["status"], "OK")
