"""Regression contracts for capacity observations."""



from alpha_research.application.queries.progress import observed_pipeline_metrics
from tests.simulation_case import SimulationCase


class CapacityObservationTests(SimulationCase):
    def test_diagnostics_partition_only_owned_pending_without_releasing_slots(self):
        self.loss()
        self.assertEqual(self.queue()["unresolved"],1)
        self.assertEqual(self.task_progress(self.register())["expression_queue"]["unresolved"],0)
        self.assertEqual(self.occupied(),2)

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
        self.scenario()
        self.assertEqual(self.queue()["published_groups"],0)
        self.publish()
        self.assertEqual(self.queue()["waiting_expressions"],1)
        self.assertEqual(self.attempts(),0)

    def test_retained_marker_integrals_include_pending_and_completed_across_restart(self):
        submitted=self.submit()
        self.reopen()
        self.assertEqual(self.current()["marker_id"],submitted["marker_id"])
        self.complete()
        self.assertEqual(self.again()["marker_id"],submitted["marker_id"])

    def test_verified_terminal_timing_never_releases_capacity_on_its_own(self):
        self.terminal()
        self.assertEqual(self.occupied(),2)
        self.assertEqual(self.results(),0)
