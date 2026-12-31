"""Regression contracts for async simulation recovery."""

from types import SimpleNamespace
from unittest.mock import patch

from alpha_research.application.simulation_execution import SimulationResults
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from tests.simulation_case import SimulationCase


class AsyncSimulationRecoveryTests(SimulationCase):
    def test_original_reader_starts_with_no_free_platform_slots(self):
        self.scenario(slots=1)
        self.groups.submit(self.grant,self.stage())
        self.complete()
        self.reopen()
        packet = self.again()
        self.assertEqual(packet["status"], "READ_BACK")
        self.assertEqual(packet["results"][0]["alpha_id"], "AA")
        self.assertEqual(len(self.posts),1)

    def test_missing_location_keeps_original_unknown_and_no_job(self):
        self.assertIsNone(self.loss(status=201)["location"])
        self.assertEqual(self.attempts(),1)

    def test_reopened_submission_keeps_group_marker_and_reads_original_attempt(self):
        original = self.submit()
        self.assertIsNotNone(original["charged_at"])
        self.assertIsNotNone(original["marker_id"])
        self.assertEqual(self.posts[0]["settings"]["region"], "USA")
        group = self.current()["group"]
        self.reopen()
        self.assertEqual(self.current()["request_sha"], original["request_sha"])
        self.assertEqual(self.current()["group"], group)
        self.assertEqual(self.current()["marker_id"], original["marker_id"])
        self.refuse(self.packet)
        self.complete()
        packet = self.again()
        self.assertEqual(packet["status"], "READ_BACK")
        self.assertEqual(packet["attempt_id"], original["attempt_id"])
        self.assertEqual(packet["marker_id"], original["marker_id"])
        self.assertEqual(packet["results"][0]["alpha_id"], "AA")
        self.assertEqual(len(self.posts), 1)

    def test_running_request_stays_submitted_and_rejects_changed_batch(self):
        row = self.submit()
        self.assertEqual(self.current()["attempt_status"], "SUBMITTED")
        self.assertFalse(self.reads)
        self.refuse(row)
        self.refuse(row, batch_id="different")
        self.assertEqual(self.current()["location"], row["location"])
        self.assertEqual(self.attempts(), 1)
        self.reads["/simulations/one"] = {"status": "RUNNING"}
        self.assertEqual(self.again()["attempt_status"], "SUBMITTED")
        self.assertEqual(self.results(), 0)

    def test_empty_poll_and_retry_advice_wait_on_the_original_location_until_timeout(self):
        original = self.submit()
        elapsed, reads = 0.0, []

        def pause(seconds):
            nonlocal elapsed
            elapsed += seconds

        def empty():
            raise ValueError("Empty status body")

        responses = iter([
            SimpleNamespace(status_code=202, headers={}, json=empty),
            SimpleNamespace(status_code=204, headers={"Retry-After": "0.5"}, content=b""),
            SimpleNamespace(status_code=200, headers={"Retry-After": "0.75"}, json=empty),
            SimpleNamespace(status_code=429, headers={"Retry-After": "3"}),
            SimpleNamespace(status_code=503, headers={"Retry-After": "10"}),
        ])

        def poll(method, path, **kwargs):
            self.assertEqual((method, path), ("GET", original["location"]))
            reads.append(elapsed)
            return next(responses)

        worker = SimulationResults(read=self.groups.read, context=self.groups.context, reconcile=self.groups.reconcile,
                                   verify_tags=None, check_stop=lambda: None, wait_seconds=8)
        with (patch.object(self.client, "request", side_effect=poll),
              patch("alpha_research.application.simulation_execution.monotonic", lambda: elapsed),
              patch("alpha_research.application.simulation_execution.sleep", pause),
              self.assertRaisesRegex(TaskStorageError, "SIMULATION_RECONCILIATION_REQUIRED")):
            worker.collect(self.grant, "one")
        self.assertEqual(reads, [0, 2, 2.5, 3.25, 6.25])
        self.assertEqual(elapsed, 8)
        self.assertEqual(self.current()["attempt_status"], "SUBMITTED")
        self.assertEqual(self.queue()["submitted"], 1)
        self.assertEqual(self.results(), 0)
        self.complete()
        result = self.again()
        self.assertEqual(result["status"], "READ_BACK")
        self.assertEqual(result["attempt_id"], original["attempt_id"])
        self.assertEqual(len(self.posts), 1)

    def test_async_resume_rejects_native_super_request(self):
        self.submit()
        self.complete(type="SUPER")
        with self.assertRaises(PlatformError):
            self.again()
        self.assertEqual(self.results(),0)

    def test_read_only_database_role_cannot_resume_simulation(self):
        from alpha_research.application.task_composition import open_database_simulations

        packet = self.submit()
        environment = {**self.env, "ALPHA_RESEARCH_DB_RUNTIME_DSN": self.dsn + " user=task_reader"}
        with open_database_simulations(runtime=self.runtime, environment=environment) as readonly:
            with patch.object(self.client, "request") as network:
                with self.assertRaisesRegex(TaskStorageError, "SUBMISSION_NOT_AUTHORIZED"):
                    readonly.submit(self.grant, packet)
                with self.assertRaises(TaskStorageError) as denied:
                    readonly.reconcile(self.grant.research_id, "one")
                self.assertEqual(denied.exception.sqlstate, "42501")
                network.assert_not_called()
        self.assertEqual(self.current()["attempt_id"], packet["attempt_id"])
        self.assertEqual(self.attempts(), 1)

    def test_zero_allocation_cannot_start_a_recovery_reader(self):
        self.charge()
        with self.assertRaises(TaskStorageError):
            self.groups.reconcile(self.grant.research_id,"missing")
        self.assertEqual(self.attempts(),0)

    def test_only_proven_unsent_group_can_retry_without_recharging(self):
        original = self.unsent()
        self.assertFalse(self.posts)
        self.assertIsNone(original["location"])
        self.assertEqual(self.attempts(), 1)
        self.assertEqual(self.current()["attempt_status"], "PROVEN_UNSENT")
        self.assertEqual(self.current()["intent_id"], original["intent_id"])
        self.assertEqual(len(self.reader.batches(self.task["task_id"])["rows"]), 1)
        self.reopen()
        again = self.retry(original)
        self.assertEqual(again["attempt_status"], "SUBMITTED")
        self.assertEqual(original["intent_id"], again["intent_id"])
        self.assertEqual(original["charged_at"], again["charged_at"])
        self.refuse(original)
        self.complete()
        self.assertEqual(self.again()["status"], "READ_BACK")

    def test_real_group_recovery_preserves_unknown_and_charges_only_queued_sibling(self):
        self.additional_groups = {"next": "z"}
        original=self.loss()
        sibling=self.stage("z",key="next")
        self.assertNotEqual(original["intent_id"],sibling["intent_id"])
        self.assertEqual(self.current()["attempt_status"],"UNKNOWN")
