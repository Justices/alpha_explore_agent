"""Replay binds the original position, dispatch and research identity."""

from dataclasses import replace

from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase


class ModelPositionTests(ModelCase):
    def test_unicode_position_round_trips_across_replay(self):
        self.route()
        ticket = self.replay(position="field/研究/" + "x" * 123)
        self.assertEqual(self.model.read(ticket)["ticket"], ticket)


class ModelBindingTests(ModelCase):
    def test_path_like_call_ids_are_invalid(self):
        self.route()
        for key in ("../other", "/foreign"):
            with self.assertRaises(TaskStorageError):
                self.model.read(dict(self.reserve(), call_id=key))

    def test_swapped_call_id_with_same_context_is_not_readable(self):
        self.route()
        first = self.replay()
        second = self.reserve("second")
        with self.assertRaises(TaskStorageError):
            self.model.read(dict(first, call_id=second["call_id"]))

    def test_tampered_original_input_blocks_verified_budget_replay(self):
        self.route()
        self.conflict(context_json='{"dataset_id":"demo","round_index":55}')

    def test_different_task_cannot_use_saved_position(self):
        self.route()
        self.conflict(task="select_dataset")

    def test_different_dataset_is_rejected_before_reservation(self):
        self.route()
        with self.assertRaises(TaskStorageError):
            self.reserve(request=replace(self.request, context_json='{"dataset_id":"other"}'))
        self.assertEqual(self.totals()["calls"], 0)

    def test_changed_dispatch_cannot_reserve_call(self):
        self.route()
        with self.assertRaises(TaskStorageError):
            self.reserve(batch=dict(self.batch, dispatch_id="swapped"))
        self.assertEqual(self.totals()["calls"], 0)

    def test_foreign_research_id_cannot_reserve_call(self):
        self.route()
        with self.assertRaises(ValueError):
            self.reserve(batch=dict(self.batch, research_id="another"))
        self.assertEqual(self.totals()["calls"], 0)
