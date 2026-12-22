"""Regression contracts for strict state records."""

import json
import unittest

from alpha_research.domain.task_execution import TaskStorageError
from tests.postgresql_instance import (
    checkpoint_evidence,
    offline_checkpoints,
    regression_cluster,
)


class StrictStateRecordTests(unittest.TestCase):
    def test_duplicate_and_nonfinite_record_never_admitted(self):
        from alpha_research.state.json_contract import (
            _forbid_nonfinite,
            _no_duplicate_fields,
        )

        for raw in ('{"n":1,"n":2}', '{"n":NaN}', '{"n":Infinity}'):
            with self.assertRaises(ValueError):
                json.loads(raw, object_pairs_hook=_no_duplicate_fields, parse_constant=_forbid_nonfinite)

    def test_boolean_schema_version_cannot_equal_integer_schema(self):
        from alpha_research.state.records import validate_record

        with self.assertRaisesRegex(ValueError, "schema version"):
            validate_record("candidate", {"schema_version": True})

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
