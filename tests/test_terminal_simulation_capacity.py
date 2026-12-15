"""A failed research outcome need not occupy a finished platform simulation."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from alpha_research.integrations.brain.common import PlatformNetworkError, PlatformSimulationError
from alpha_research.integrations.brain.runtime.ledger import SubmissionLedger
from alpha_research.integrations.brain.runtime.simulation_failures import save_simulation_failure
from alpha_research.state.store import atomic_write_json, file_sha256, read_json


class TerminalSimulationCapacityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.batch = self.root / "state/platform/cases/case/sessions/run/batches/group"
        self.batch.parent.mkdir(parents=True)
        self.path = lambda suffix: self.batch.with_suffix(suffix + ".json")
        atomic_write_json(self.path(".request"), {"variants": [{}, {}]})
        atomic_write_json(self.path(".admission"), {"receipt": "original"})
        self.marker = {"account_namespace": "account", "submission_attempt_id": "attempt",
                       "request_sha256": file_sha256(self.path(".request")),
                       "receipt_sha256": file_sha256(self.path(".admission"))}
        atomic_write_json(self.path(".post_started"), self.marker)
        self.evidence = {"schema_version": 1, "request_sha256": self.marker["request_sha256"],
                         "receipt_sha256": self.marker["receipt_sha256"],
                         "resume_url": "/simulations/P", "failed_location": "/simulations/P",
                         "response": {"status": "ERROR", "children": ["C1", "C2"]},
                         "children": [
                             {"location": "/simulations/C1", "response": {"id": "C1", "status": "ERROR"}},
                             {"location": "/simulations/C2", "response": {"id": "C2", "status": "CANCELLED"}},
                         ]}
        self.progress = {**self.marker, "status": "SUBMITTED", "resume_url": "/simulations/P"}
        self.failure_path = self.path(".failure." + "a" * 32)
        self.publish()
        self.ledger = SubmissionLedger(self.root / "state")

    def publish(self):
        atomic_write_json(self.failure_path, self.evidence)
        self.progress["last_failure"] = {"operation": "READ_SIMULATION", "error_code": "SIMULATION_PLATFORM_FAILED",
                                         "evidence_ref": str(self.failure_path),
                                         "evidence_sha256": file_sha256(self.failure_path)}
        atomic_write_json(self.path(".progress"), self.progress)

    def pending(self):
        return len(list(self.ledger.pending("account")))

    def test_all_children_terminal_release_slot_preserving_every_original_record(self):
        before = {path: path.read_bytes() for path in self.batch.parent.iterdir()}
        self.assertEqual(self.pending(), 0)
        self.assertEqual(before, {path: path.read_bytes() for path in self.batch.parent.iterdir()})
        self.assertEqual(list(self.ledger.submissions("account"))[0][2], True)

    def test_mixed_completed_and_failed_children_release_occupancy_only(self):
        self.evidence["children"][1]["response"] = {"id": "C2", "status": "COMPLETE", "alpha": "A2"}
        self.publish()
        self.assertEqual(self.pending(), 0)

    def test_failed_child_of_completed_parent_requires_all_sibling_receipts(self):
        self.evidence["parent_response"] = {"status": "COMPLETE", "children": ["C1", "C2"]}
        self.evidence["failed_location"] = "/simulations/C1"
        self.evidence["response"] = {"id": "C1", "status": "ERROR"}
        self.publish()
        self.assertEqual(self.pending(), 0)
        self.evidence["children"].pop()
        self.publish()
        self.assertEqual(self.pending(), 1)

    def test_incomplete_or_mismatched_children_keep_occupancy(self):
        original = deepcopy(self.evidence)
        cases = [
            lambda e: e["children"][1]["response"].update(status="RUNNING"),
            lambda e: e["children"][1].update(read_error="NETWORK_READ_UNAVAILABLE"),
            lambda e: e["children"].pop(),
            lambda e: e["children"][1]["response"].update(id="WRONG"),
            lambda e: e["response"].update(children=["C1", "C1"]),
            lambda e: e["children"][1].update(location="/simulations/WRONG"),
            lambda e: e.update(failed_location="/simulations/OTHER"),
            lambda e: e.update(request_sha256="0" * 64),
            lambda e: e.update(resume_url="/simulations/OTHER"),
            lambda e: e["response"].update(status="RUNNING"),
        ]
        for index, mutate in enumerate(cases):
            with self.subTest(index=index):
                self.evidence = deepcopy(original)
                mutate(self.evidence)
                self.publish()
                self.assertEqual(self.pending(), 1)

    def test_unknown_post_or_invalid_digests_never_free_capacity(self):
        original = deepcopy(self.progress)
        for change in ({"resume_url": None}, {"request_sha256": "0" * 64},
                       {"receipt_sha256": "0" * 64}, {"submission_attempt_id": "other"}):
            with self.subTest(change=change):
                self.progress = {**deepcopy(original), **change}
                self.publish()
                self.assertEqual(self.pending(), 1)
        self.progress = original
        self.publish()
        self.failure_path.write_text('{}', encoding="utf-8")
        self.assertEqual(self.pending(), 1)

    def test_missing_or_outside_failure_evidence_keeps_occupancy(self):
        self.failure_path = self.root / ("outside.failure." + "a" * 32 + ".json")
        self.publish()
        self.assertEqual(self.pending(), 1)
        self.failure_path.unlink()
        self.assertEqual(self.pending(), 1)

    def test_request_drift_cannot_use_prior_terminal_proof(self):
        atomic_write_json(self.path(".request"), {"variants": [{}, {}, {}]})
        self.assertEqual(self.pending(), 1)

    def test_later_failed_get_does_not_forget_already_verified_terminal_evidence(self):
        original = self.failure_path.read_bytes()
        collector = Mock()
        collector._readback_request.side_effect = PlatformNetworkError("NETWORK_READ_UNAVAILABLE")
        save_simulation_failure(collector, {"variants": [{}, {}]},
            {"post_started": self.path(".post_started"), "progress": self.path(".progress"),
             "output": self.path("")}, self.progress,
            PlatformSimulationError("/simulations/P", self.evidence["response"]))
        progress = read_json(self.path(".progress"))
        self.assertNotEqual(progress["last_failure"]["evidence_ref"], str(self.failure_path))
        self.assertEqual(self.pending(), 0)
        self.assertEqual(self.failure_path.read_bytes(), original)
        # A durable pointer is never a substitute for verifying its evidence.
        self.failure_path.write_text('{}', encoding="utf-8")
        self.assertEqual(self.pending(), 1)


    def test_first_verified_terminal_timestamp_is_bound_and_preserved_on_later_read_failure(self):
        from datetime import datetime, timezone, timedelta
        from alpha_research.integrations.brain.runtime.capacity_timing import _attempt_intervals

        now = datetime.now(timezone.utc)
        stamp = lambda seconds: (now + timedelta(seconds=seconds)).isoformat()
        self.marker.update(admission_ready_at=stamp(-4), post_started_at=stamp(-3))
        atomic_write_json(self.path(".post_started"), self.marker)
        self.progress.update(receipt_recorded_at=stamp(-2))
        original_children = deepcopy(self.evidence["children"])
        self.evidence["children"] = []
        self.publish()
        self.assertEqual(self.pending(), 1)
        collector = Mock()
        collector._readback_request.side_effect = lambda location: next(
            row["response"] for row in original_children if row["location"] == location)
        collector.transport.json.side_effect = lambda value: value
        paths = {"post_started": self.path(".post_started"), "progress": self.path(".progress"),
                 "output": self.path("")}
        failure = PlatformSimulationError("/simulations/P", self.evidence["response"])
        save_simulation_failure(collector, {"variants": [{}, {}]}, paths, self.progress, failure)
        progress = read_json(paths["progress"])
        observed = progress["terminal_capacity_observed_at"]
        digest = progress["terminal_capacity_evidence_sha256"]
        self.assertEqual(digest, progress["terminal_failure"]["evidence_sha256"])
        self.assertEqual(self.pending(), 0)
        row = _attempt_intervals(paths["post_started"], self.marker, progress,
                                 datetime.now(timezone.utc))
        self.assertFalse(row["pending"])
        self.assertAlmostEqual(row["unconfirmed_receipt_slot_ms"], 1000)

        collector._readback_request.side_effect = PlatformNetworkError("NETWORK_READ_UNAVAILABLE")
        save_simulation_failure(collector, {"variants": [{}, {}]}, paths, progress, failure)
        later = read_json(paths["progress"])
        self.assertEqual(later["terminal_capacity_observed_at"], observed)
        self.assertEqual(later["terminal_capacity_evidence_sha256"], digest)
        self.assertEqual(self.pending(), 0)
        later["terminal_capacity_evidence_sha256"] = "wrong"
        with self.assertRaises(ValueError):
            _attempt_intervals(paths["post_started"], self.marker, later, datetime.now(timezone.utc))
        self.assertEqual(self.pending(), 0)


if __name__ == "__main__":
    unittest.main()
