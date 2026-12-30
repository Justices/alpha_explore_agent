"""Regression contracts for simulation staging."""

from unittest.mock import patch
from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.state.postgresql.simulations import SimulationStore
from tests.simulation_case import SimulationCase


class StagingTests(SimulationCase):
    def test_published_and_prepared_groups_cannot_send_before_charge(self):
        self.scenario()
        self.assertEqual(self.queue()["published_groups"], 0)
        unit = self.publish()
        self.assertFalse(self.publish()["new_publication"])
        self.assertEqual(self.current()["unit_id"], unit["unit_id"])
        self.assertEqual(self.queue()["waiting_expressions"], 1)
        self.refuse(unit)
        self.refuse(dict(unit, status="CHARGED", charged_at="now"))
        with self.assertRaises(TaskStorageError):
            self.groups.charge(self.grant, self.batch, unit)
        prepared = self.groups.prepare(self.grant, self.batch, unit)
        self.assertEqual(prepared["status"], "PREPARED")
        self.refuse(prepared)
        self.assertEqual(self.attempts(), 0)

    def test_competing_stage_has_one_winner(self):
        self.scenario()
        states = self.race(lambda i: self.publish()["new_publication"])
        self.assertCountEqual(states, [True, False])
        self.assertEqual(self.queue()["published_groups"], 1)

    def test_prepare_failure_preserves_publication_and_blocks_post(self):
        self.scenario()
        unit = self.publish()
        with (
            patch.object(SimulationStore, "change", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")),
            self.assertRaises(TaskStorageError),
        ):
            self.groups.prepare(self.grant, self.batch, unit)
        self.reopen()
        self.assertEqual(self.current()["status"], "PUBLISHED")
        self.refuse(unit)

    def test_global_stop_flag_rejects_stage(self):
        self.scenario()
        self.writer.stop(self.task, reason="before stage")
        with self.assertRaises(TaskStorageError):
            self.publish()
        self.assertEqual(self.attempts(), 0)

    def test_stop_created_during_scope_recheck_blocks_staging(self):
        packet = self.stop_at_marker()
        self.refuse(packet, request_sha="changed")
        self.assertEqual(self.occupied(), 2)

    def test_account_changed_after_charge_blocks_post(self):
        self.charge()
        self.client.catalog_account = "different"
        with self.assertRaises(PlatformError):
            self.groups.submit(self.grant, self.packet)
        self.assertFalse(self.posts)

    def test_charged_group_is_stable_across_reads_and_reopen(self):
        row = self.charge()
        initial = self.current()
        self.assertIsNotNone(initial["charged_at"])
        self.assertEqual(initial["intent_id"], row["intent_id"])
        self.assertEqual(initial["unit_id"], row["unit_id"])
        self.assertEqual(self.queue()["published_groups"], 1)
        self.assertEqual(self.current(), initial)
        self.reopen()
        self.assertEqual(self.current(), initial)
        self.assertEqual(self.attempts(), 0)

    def test_missing_canonical_index_requires_reconciliation(self):
        self.charge()
        with self.assertRaises(TaskStorageError):
            self.current("missing")
        self.assertEqual(self.attempts(), 0)

    def test_marker_failure_cannot_authorize_submission(self):
        saved = self.crash("mark")
        self.assertIsNone(saved["marker_id"])
        self.refuse(saved)

    def test_submission_rejects_any_change_to_the_charged_identity(self):
        row = self.charge()
        for field, value in (
            ("unit_id", str(uuid4())), ("intent_id", None),
            ("batch_id", "foreign"), ("research_id", "foreign"),
            ("request_sha", "0" * 64), ("group_sha", "f" * 64),
        ):
            with self.subTest(field=field):
                self.refuse(row, **{field: value})
                self.assertEqual(self.current()["group_sha"], row["group_sha"])
                self.assertEqual(self.attempts(), 0)

    def test_reciprocal_index_corruption_rejects_any_task(self):
        self.additional_groups = {"other": "z"}
        self.scenario()
        first = self.stage()
        other = self.stage("z", key="other")
        self.refuse(first, intent_id=other["intent_id"])
