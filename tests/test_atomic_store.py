"""Regression contracts for atomic store."""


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


class AtomicStoreTests(unittest.TestCase):
    def test_nested_json_round_trip_and_no_temporary_files(self):
        value={"items":[1,{"deep":["中文",None]}]}
        self.assertEqual(checkpoint_evidence(value=value)["value"],value)

    def test_deep_record_reuses_directory_without_repeating_long_filename(self):
        key="research-"+"a"*640
        with offline_checkpoints(*regression_cluster()) as journal:
            state={"mode":"offline_mock","request":{"research_id":key},"status":"open"}
            journal.save(state)
            journal.save(state)
            self.assertEqual(journal.read(key),state)

    def test_replace_failure_preserves_previous_state_and_cleans_temporary(self):
        with offline_checkpoints(*regression_cluster()) as journal:
            state={"mode":"offline_mock","request":{"research_id":"a"},"status":"open"}
            journal.save(state)
            with self.assertRaises(TaskStorageError):
                journal.save(dict(state,state_sha256="0"*64,status="new"))
            self.assertEqual(journal.read("a"),state)

    def test_hard_interrupt_before_replace_preserves_previous_state(self):
        from alpha_research.state.postgresql import offline
        with offline_checkpoints(*regression_cluster()) as journal:
            state={"mode":"offline_mock","request":{"research_id":"a"},"status":"before"}
            journal.save(state)
            original=offline.result
            def interrupt(*args):
                original(*args)
                raise KeyboardInterrupt
            with patch.object(offline,"result",interrupt),self.assertRaises(KeyboardInterrupt):
                journal.save(dict(state,status="after"))
            self.assertEqual(journal.read("a"),state)

    def test_serialization_error_never_replaces_existing_state(self):
        with offline_checkpoints(*regression_cluster()) as journal:
            state={"mode":"offline_mock","request":{"research_id":"a"},"status":"open"}
            journal.save(state)
            with self.assertRaises(ValueError):
                journal.save(dict(state,value=float("nan")))
            self.assertEqual(journal.read("a"),state)

    def test_file_content_fsync_is_part_of_atomic_publication(self):
        _,admin=regression_cluster()
        self.assertEqual(admin.execute("SHOW fsync").fetchone()[0],"on")
        self.assertEqual(admin.execute("SHOW synchronous_commit").fetchone()[0],"on")
        self.assertEqual(checkpoint_evidence(complete=True),{"complete":True})

    def test_parallel_independent_writers_publish_whole_json(self):
        with offline_checkpoints(*regression_cluster()) as journal:
            def save(i):
                doc={"mode":"offline_mock","request":{"research_id":str(i)},"items":[i]*100}
                journal.save(doc)
                self.assertEqual(journal.read(str(i)),doc)
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(save,range(8)))

    def test_sealed_ledger_uses_same_durable_atomic_writer(self):
        with offline_checkpoints(*regression_cluster()) as journal:
            row={"mode":"offline_mock","request":{"research_id":"ledger"},"calls":[]}
            journal.save(row)
            self.assertTrue(is_sealed_state(journal.read("ledger")))
            row["calls"].append("forged")
            self.assertFalse(is_sealed_state(row))
