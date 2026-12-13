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

    def test_retained_marker_integrals_include_pending_and_completed_across_restart(self):
        from datetime import datetime, timezone, timedelta
        from alpha_research.integrations.brain.runtime.capacity_timing import retained_occupancy_timing

        base = datetime(2026, 12, 13, tzinfo=timezone.utc)
        stamp = lambda seconds: (base + timedelta(seconds=seconds)).isoformat()
        ledger = Mock()
        ledger.owner.side_effect = lambda path, marker: marker.get("task_id")
        def attempt(name, start, receipt=None, end=None, *, task="task", account="account"):
            path = Path(name + ".post_started.json")
            marker = {"submission_attempt_id": name, "request_sha256": "request",
                      "receipt_sha256": "receipt", "task_id": task,
                      "account_namespace": account, "post_started_at": stamp(start),
                      "admission_ready_at": stamp(start - 1)}
            progress = {**marker, "status": "SUBMITTING"}
            if receipt is not None:
                progress.update(status="SUBMITTED", receipt_recorded_at=stamp(receipt),
                                resume_url="/simulations/" + name)
            if end is not None:
                progress.update(status="COMPLETE", capacity_completed_at=stamp(end))
            return path, marker, progress

        complete = attempt("complete", 2, 3, 6)
        unknown = attempt("unknown", 4)
        known = attempt("known", 5, 7)
        old = attempt("old", 3)
        del old[1]["post_started_at"]
        backwards = attempt("backwards", 6, 5)
        mismatch = attempt("mismatch", 1)
        mismatch[2]["request_sha256"] = "wrong"
        ledger.records.return_value = [complete, unknown, known, old, backwards, mismatch,
                                       attempt("foreign", 2, task="other"),
                                       attempt("accountless", 2, account=None),
                                       attempt("differentaccount", 2, account="other")]
        result = retained_occupancy_timing(ledger, "account", "task",
                                           now=base + timedelta(seconds=10))
        self.assertEqual(result["retained_attempts"], 6)
        self.assertEqual(result["measured_attempts"], 3)
        self.assertEqual(result["unmeasured_attempts"], 3)
        self.assertEqual(result["measured_pending_attempts"], 2)
        self.assertEqual(result["marker_slot_ms"], 15000)
        self.assertEqual(result["unconfirmed_receipt_slot_ms"], 9000)
        self.assertEqual(result["recorded_receipt_slot_ms"], 6000)
        self.assertEqual(result["admission_to_marker_ms"], 3000)
        # A later independent read extends only the still-pending intervals.
        later = retained_occupancy_timing(ledger, "account", "task",
                                          now=base + timedelta(seconds=12))
        self.assertEqual(later["marker_slot_ms"], 19000)
        self.assertEqual(later["unconfirmed_receipt_slot_ms"], 11000)
        self.assertEqual(later["recorded_receipt_slot_ms"], 8000)
        ledger.records.return_value = [old]
        self.assertIsNone(retained_occupancy_timing(ledger, "account", "task", now=base)["marker_slot_ms"])
        ledger.records.side_effect = OSError("unreadable ledger")
        self.assertIsNone(retained_occupancy_timing(ledger, "account", "task", now=base))

    def test_verified_terminal_timing_never_releases_capacity_on_its_own(self):
        from datetime import datetime, timezone
        from unittest.mock import patch
        from alpha_research.integrations.brain.runtime.capacity_timing import retained_occupancy_timing

        marker = {"submission_attempt_id": "attempt", "request_sha256": "request",
                  "receipt_sha256": "receipt", "account_namespace": "account",
                  "admission_ready_at": "2026-12-13T00:00:00+00:00",
                  "post_started_at": "2026-12-13T00:00:01+00:00"}
        progress = {**marker, "status": "SUBMITTED", "resume_url": "/simulations/known",
                    "receipt_recorded_at": "2026-12-13T00:00:02+00:00",
                    "terminal_capacity_observed_at": "2026-12-13T00:00:05+00:00",
                    "terminal_capacity_evidence_sha256": "terminal-proof"}
        ledger = Mock()
        ledger.records.return_value = [(Path("test.post_started.json"), marker, progress)]
        ledger.owner.return_value = "task"
        now = datetime(2026, 12, 13, 0, 0, 10, tzinfo=timezone.utc)
        with patch("alpha_research.integrations.brain.runtime.capacity_timing.terminal_failure_evidence",
                   return_value={"evidence_sha256": "terminal-proof"}):
            settled = retained_occupancy_timing(ledger, "account", "task", now=now)
            self.assertEqual(settled["marker_slot_ms"], 4000)
            self.assertEqual(settled["measured_pending_attempts"], 0)
        with patch("alpha_research.integrations.brain.runtime.capacity_timing.terminal_failure_evidence",
                   return_value=None):
            held = retained_occupancy_timing(ledger, "account", "task", now=now)
            self.assertEqual(held["marker_slot_ms"], 9000)
            self.assertEqual(held["measured_pending_attempts"], 1)
        ledger.pending.assert_not_called()
