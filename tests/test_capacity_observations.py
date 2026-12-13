"""Offline observation contract: diagnostic capacity is never admission."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from alpha_research.application.queries.progress import observed_pipeline_metrics
from alpha_research.integrations.brain.runtime.capacity import TaskSimulationCapacity
from alpha_research.state.store import atomic_write_json


class CapacityObservationTests(TestCase):
    def test_diagnostics_partition_only_owned_pending_without_releasing_slots(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            state = root / "owned"
            ledger = Mock()
            identity = Mock()
            identity.namespace.return_value = "account"
            binding = SimpleNamespace(task_id=None, state_root=state,
                                      shared_state=root / "shared", slots=4)
            marker = {"submission_attempt_id": "attempt", "request_sha256": "request",
                      "receipt_sha256": "receipt"}
            known = state / "platform" / "known.post_started.json"
            unknown = state / "platform" / "unknown.post_started.json"
            invalid = state / "platform" / "invalid.post_started.json"
            foreign = root / "other" / "platform" / "foreign.post_started.json"
            ledger.pending.return_value = [(p, marker) for p in (known, unknown, invalid, foreign)]
            atomic_write_json(known.with_suffix("").with_suffix(".progress.json"),
                              {**marker, "status": "SUBMITTED", "resume_url": "/simulations/known"})
            atomic_write_json(unknown.with_suffix("").with_suffix(".progress.json"),
                              {**marker, "status": "SUBMITTING"})
            atomic_write_json(invalid.with_suffix("").with_suffix(".progress.json"),
                              {**marker, "status": "SUBMITTED", "request_sha256": "wrong",
                               "resume_url": "/simulations/invalid"})
            capacity = TaskSimulationCapacity(binding=binding, ledger=ledger, identity=identity)
            base = {"limit": 8, "pending": 4, "available": 1}
            self.assertEqual(capacity.snapshot(), base)
            self.assertEqual(capacity.snapshot(include_diagnostics=True),
                             {**base, "task_reserved": 4, "task_pending": 3,
                              "task_receipt_recorded": 1, "task_unconfirmed": 2})
            self.assertEqual(capacity.snapshot(), base)

    def test_sampled_waits_exclude_unobserved_partitions_and_keep_zero_distinct(self):
        def event(phase, **metrics):
            return {"phase": phase, "workflow": "regular", "metrics": metrics}

        valid = {"available": 0, "task_pending": 2, "task_receipt_recorded": 1,
                 "task_unconfirmed": 1, "ready_head": 1}
        rows = [event("slot_capacity_sample", **valid),
                event("slot_capacity_sample", available=2, ready_head=1),
                event("slot_blocked_interval", wait_ms=100, **valid),
                event("slot_blocked_interval", wait_ms=25, available=0, ready_head=0),
                event("slot_blocked_interval", wait_ms=500, available=1),
                event("slot_blocked_interval", wait_ms=-1, **valid),
                event("slot_blocked_interval", wait_ms=30, available=0, task_pending=1,
                      task_receipt_recorded=1, task_unconfirmed=1)]
        metrics = observed_pipeline_metrics(rows)["capacity"]
        self.assertEqual(metrics["ready_head_available_samples"], 1)
        self.assertEqual(metrics["ready_head_blocked_samples"], 1)
        self.assertEqual(metrics["blocked_intervals"], 3)
        self.assertEqual(metrics["classified_intervals"], 1)
        self.assertEqual(metrics["blocked_wait_ms"], 155)
        self.assertEqual(metrics["ready_head_blocked_wait_ms"], 100)
        self.assertEqual(metrics["estimated_unconfirmed_slot_ms"], 100)
        self.assertEqual(metrics["estimated_receipt_recorded_slot_ms"], 100)
        self.assertIsNone(observed_pipeline_metrics([])["capacity"]["estimated_unconfirmed_slot_ms"])
        zero = event("slot_blocked_interval", wait_ms=50, available=0, task_pending=1,
                     task_receipt_recorded=1, task_unconfirmed=0)
        self.assertEqual(observed_pipeline_metrics([zero])["capacity"]["estimated_unconfirmed_slot_ms"], 0)

    def test_fixture_published_demand_integral_distinguishes_idle_from_no_demand(self):
        from tests.benchmark_research_pipeline import published_demand_metrics
        from datetime import datetime, timezone
        def published(at, count):
            return {"phase": "groups_published", "time": datetime.fromtimestamp(
                at, tz=timezone.utc).isoformat(), "metrics": {"groups": count}}
        result = published_demand_metrics(
            [published(1, 2), published(10, 1)],
            [(2, 4), (3, 5), (11, 12)], 2)
        # Two idle demand slots from 1->2, one from 2->3,
        # no demand in the 5->10 gap, one from 10->11.
        self.assertEqual(result["synthetic_service_slot_seconds"], 5)
        self.assertEqual(result["idle_slot_seconds_with_published_demand"], 4)
        self.assertEqual(result["published_backlog_group_seconds"], 4)
        self.assertAlmostEqual(result["demand_conditioned_slot_utilization"], 5 / 9, places=6)
        with self.assertRaises(AssertionError):
            published_demand_metrics([published(2, 1)], [(1, 3)], 2)
