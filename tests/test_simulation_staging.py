"""Regression contracts for simulation staging."""

from unittest.mock import patch
from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.state.postgresql.simulations import SimulationStore
from tests.simulation_case import SimulationCase


class StagingTests(SimulationCase):
    def test_stage_writes_journal_before_intent_and_never_authorizes(self):
        self.scenario()
        unit = self.publish()
        prepared = self.groups.prepare(self.grant, self.batch, unit)
        self.assertEqual(prepared["status"], "PREPARED")
        self.assertEqual(self.attempts(), 0)
        self.refuse(prepared)

    def test_identical_publication_reuses_original_unit(self):
        self.scenario()
        unit = self.publish()
        self.assertFalse(self.publish()["new_publication"])
        self.assertEqual(self.current()["unit_id"], unit["unit_id"])

    def test_reused_authorization_id_is_rejected_for_different_task(self):
        self.wrong_lease(task_id=uuid4().hex)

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

    def test_orphan_intent_without_journal_requires_reconciliation(self):
        self.refuse(self.charge(), unit_id=str(uuid4()))

    def test_global_stop_flag_rejects_stage(self):
        self.scenario()
        self.writer.stop(self.task, reason="before stage")
        with self.assertRaises(TaskStorageError):
            self.publish()
        self.assertEqual(self.attempts(), 0)

    def test_missing_intent_id_prevents_submission(self):
        self.refuse(self.charge(), intent_id=None)

    def test_foreign_lease_cannot_stage(self):
        self.wrong_lease(lease=uuid4())

    def test_stop_created_during_scope_recheck_blocks_staging(self):
        self.stop_at_marker()
        self.assertEqual(self.occupied(), 2)

    def test_account_changed_after_charge_blocks_post(self):
        self.charge()
        self.client.catalog_account = "different"
        with self.assertRaises(PlatformError):
            self.groups.submit(self.grant, self.packet)
        self.assertFalse(self.posts)

    def test_canonical_index_precedes_projection_and_is_reciprocal(self):
        row = self.charge()
        self.assertEqual(self.current()["unit_id"], row["unit_id"])
        self.assertEqual(self.current()["intent_id"], row["intent_id"])
        self.assertEqual(self.queue()["published_groups"], 1)

    def test_missing_canonical_index_requires_reconciliation(self):
        self.charge()
        with self.assertRaises(TaskStorageError):
            self.current("missing")
        self.assertEqual(self.attempts(), 0)

    def test_marker_failure_cannot_authorize_submission(self):
        saved = self.crash("mark")
        self.assertIsNone(saved["marker_id"])
        self.refuse(saved)

    def test_tampered_request_is_not_accepted_from_original_digest(self):
        self.refuse(self.charge(), request_sha="0" * 64)

    def test_tampered_intent_run_and_research_id_require_reconciliation(self):
        row = self.charge()
        for field in ("batch_id", "research_id"):
            self.refuse(row, **{field: "foreign"})

    def test_intent_dispatch_permission_cannot_be_elevated(self):
        self.scenario()
        unit = self.publish()
        self.refuse(dict(unit, status="CHARGED", charged_at="now"))

    def test_reciprocal_index_corruption_rejects_any_task(self):
        self.additional_groups = {"other": "z"}
        self.scenario()
        first = self.stage()
        other = self.stage("z", key="other")
        self.refuse(first, intent_id=other["intent_id"])

    def test_repeated_reads_do_not_submit_or_mutate_intent(self):
        row = self.charge()
        initial = self.current()
        self.assertEqual(initial["intent_id"], row["intent_id"])
        for _ in range(3):
            self.assertEqual(self.current(), initial)
        self.assertEqual(self.attempts(), 0)

    def test_canonical_index_seals_immutable_staging_identity(self):
        row = self.charge()
        self.refuse(row, group_sha="f" * 64)
        self.assertEqual(self.current()["group_sha"], row["group_sha"])
