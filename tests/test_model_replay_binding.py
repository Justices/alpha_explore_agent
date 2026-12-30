"""Replay binds the original position, dispatch and research identity."""

from dataclasses import replace
from unittest.mock import Mock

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

    def test_replay_binds_input_task_and_session_to_original_position(self):
        self.route()
        saved = self.replay(times=3)
        identity = self.request.identity
        for changes in (
            {"context_json": '{"core_fields":["z"],"dataset_id":"demo"}'},
            {"context_json": '{"dataset_id":"demo","generation_policy":"different"}'},
            {"task": "select_scope"},
            {"task": "attribute_results"},
            {"identity": replace(identity, session_id="0" * 32)},
            {"identity": replace(identity, research_id="other")},
        ):
            with self.subTest(changes=changes):
                provider = Mock(side_effect=AssertionError("changed position cannot be sent"))
                with self.assertRaises((TaskStorageError, ValueError)):
                    self.invoke(provider, request=replace(self.request, **changes), model=self.reopen())
                provider.assert_not_called()
                self.assertEqual(self.model.lookup(self.grant.research_id, self.position), saved)

    def test_reservation_checks_dataset_dispatch_and_research_before_charging(self):
        self.route()
        for field, args, error in (
            ("dataset", {"request": replace(self.request, context_json='{"dataset_id":"other"}')}, TaskStorageError),
            ("dispatch", {"batch": dict(self.batch, dispatch_id="swapped")}, TaskStorageError),
            ("research", {"batch": dict(self.batch, research_id="another")}, ValueError),
        ):
            with self.subTest(field=field):
                with self.assertRaises(error):
                    self.reserve(**args)
                self.assertEqual(self.totals()["calls"], 0)
