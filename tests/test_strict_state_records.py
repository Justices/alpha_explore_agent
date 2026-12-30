"""Regression contracts for strict state records."""

import unittest

from alpha_research.domain.task_execution import TaskStorageError
from tests.postgresql_instance import (
    checkpoint_evidence,
    offline_checkpoints,
    regression_cluster,
)


class StrictStateRecordTests(unittest.TestCase):
    def test_offline_journal_rejects_live_checkpoints(self):
        with offline_checkpoints(*regression_cluster()) as journal:
            with self.assertRaises(TaskStorageError):
                journal.save({"mode": "live", "request": {"research_id": "wrong"}})
            self.assertIsNone(journal.read("wrong"))

    def test_checkpoint_rejects_all_nonfinite_numeric_values(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                checkpoint_evidence(metrics={"x": value})

    def test_strict_reader_rejects_non_objects(self):
        from alpha_research.state.sealed import seal_state

        for item in ([], None, "data", False):
            with self.assertRaises(ValueError):
                seal_state(item)
