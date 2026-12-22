"""PostgreSQL checkpoint integrity, concurrency and rollback."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.sealed import is_sealed_state
from tests.postgresql_instance import (
    checkpoint_evidence,
    offline_checkpoints,
    regression_cluster,
)


class CheckpointIntegrityTests(unittest.TestCase):
    def test_nested_checkpoint_round_trips_unicode_and_nulls(self):
        value = {"items": [1, {"deep": ["中文", None]}]}
        self.assertEqual(checkpoint_evidence(value=value)["value"], value)

    def test_long_research_id_is_stable_across_repeated_saves(self):
        key = "research-" + "a" * 640
        with offline_checkpoints(*regression_cluster()) as journal:
            state = {"mode": "offline_mock", "request": {"research_id": key}, "status": "open"}
            journal.save(state)
            journal.save(state)
            self.assertEqual(journal.read(key), state)

    def test_invalid_digest_does_not_replace_previous_checkpoint(self):
        with offline_checkpoints(*regression_cluster()) as journal:
            state = {"mode": "offline_mock", "request": {"research_id": "a"}, "status": "open"}
            journal.save(state)
            with self.assertRaises(TaskStorageError):
                journal.save(dict(state, state_sha256="0" * 64, status="new"))
            self.assertEqual(journal.read("a"), state)

    def test_interrupted_commit_rolls_back_checkpoint(self):
        from alpha_research.state.postgresql import offline

        with offline_checkpoints(*regression_cluster()) as journal:
            state = {"mode": "offline_mock", "request": {"research_id": "a"}, "status": "before"}
            journal.save(state)
            original = offline.result

            def interrupt(*args):
                original(*args)
                raise KeyboardInterrupt

            with patch.object(offline, "result", interrupt), self.assertRaises(KeyboardInterrupt):
                journal.save(dict(state, status="after"))
            self.assertEqual(journal.read("a"), state)

    def test_nonfinite_value_leaves_last_checkpoint_intact(self):
        with offline_checkpoints(*regression_cluster()) as journal:
            state = {"mode": "offline_mock", "request": {"research_id": "a"}, "status": "open"}
            journal.save(state)
            with self.assertRaises(ValueError):
                journal.save(dict(state, value=float("nan")))
            self.assertEqual(journal.read("a"), state)

    def test_postgresql_checkpoints_use_durable_commit_settings(self):
        _, admin = regression_cluster()
        self.assertEqual(admin.execute("SHOW fsync").fetchone()[0], "on")
        self.assertEqual(admin.execute("SHOW synchronous_commit").fetchone()[0], "on")
        self.assertEqual(checkpoint_evidence(complete=True), {"complete": True})

    def test_independent_writers_save_whole_documents(self):
        with offline_checkpoints(*regression_cluster()) as journal:

            def save(i):
                doc = {"mode": "offline_mock", "request": {"research_id": str(i)}, "items": [i] * 100}
                journal.save(doc)
                self.assertEqual(journal.read(str(i)), doc)

            with ThreadPoolExecutor(4) as pool:
                list(pool.map(save, range(8)))

    def test_round_trip_seal_detects_ledger_tampering(self):
        with offline_checkpoints(*regression_cluster()) as journal:
            row = {"mode": "offline_mock", "request": {"research_id": "ledger"}, "calls": []}
            journal.save(row)
            self.assertTrue(is_sealed_state(journal.read("ledger")))
            row["calls"].append("forged")
            self.assertFalse(is_sealed_state(row))


class CheckpointIsolationTests(unittest.TestCase):
    def test_research_identifiers_with_slashes_remain_distinct(self):
        with offline_checkpoints(*regression_cluster()) as journal:
            row = {"mode": "offline_mock", "request": {"research_id": "nested/a"}}
            journal.save(row)
            self.assertEqual(journal.read("nested/a"), row)
            self.assertIsNone(journal.read("a"))

    def test_separate_bindings_cannot_read_each_others_checkpoints(self):
        with (
            offline_checkpoints(*regression_cluster()) as writer,
            offline_checkpoints(*regression_cluster()) as other,
        ):
            row = {"mode": "offline_mock", "request": {"research_id": "sibling"}}
            writer.save(row)
            self.assertIsNone(other.read("sibling"))
            self.assertIsNone(other.read("../sibling"))
