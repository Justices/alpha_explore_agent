"""Regression contracts for simulation failure diagnostics."""

from unittest.mock import patch

import requests

from alpha_research.application.database import database_scope
from alpha_research.application.simulation_execution import SimulationResults
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.database_groups import DatabaseGroups
from alpha_research.state.postgresql.simulations import SimulationStore
from tests.simulation_case import SimulationCase


class SimulationFailureDiagnosticsTests(SimulationCase):
    def collect(self):
        worker = SimulationResults(read=self.groups.read, context=self.groups.context, reconcile=self.groups.reconcile,
                                   verify_tags=None, check_stop=self.fail, wait_seconds=1)
        return worker.collect(self.grant, "one")

    def test_resource_failure_reads_children_and_persists_original_evidence(self):
        self.children(second="ERROR")
        message = "Your simulation probably took too much resource."
        self.reads["/simulations/second"]["message"] = message
        with self.assertRaisesRegex(TaskStorageError, "SIMULATION_RESOURCE_LIMIT"):
            self.collect()
        self.assertEqual(self.again()["observation"]["member_responses"][1]["message"], message)
        self.assertEqual(self.queue()["unresolved"], 0)
        self.assertEqual(len(self.posts), 1)

    def test_remote_error_text_is_saved_but_not_transmitted_as_ui_message(self):
        packet = self.terminal("untrusted remote error")
        with self.assertRaisesRegex(TaskStorageError, "SIMULATION_PLATFORM_FAILED"):
            self.collect()
        self.assertIn("untrusted remote error", str(packet["observation"]))
        self.assertNotIn("untrusted remote error", str(self.queue()))
        self.assertNotIn("untrusted remote error", str(self.reader.report("tasks")))

    def test_unreadable_child_does_not_erase_known_parent_failure(self):
        self.children(parent="ERROR")
        self.reads["/simulations/first"] = {"status": "RUNNING"}
        self.reads["/simulations/one"]["message"] = "private platform detail"
        pending = self.again()
        self.assertEqual(pending["attempt_status"], "SUBMITTED")
        self.assertIsNone(pending["observation"])
        saved = pending["pending_diagnostic"]
        self.assertEqual(saved["parent_response"], self.reads["/simulations/one"])
        self.assertEqual(saved["missing_members"], [1])
        self.assertEqual(saved["children"][0]["response"], self.reads["/simulations/first"])
        self.assertEqual(saved["children"][0]["read_error"], "PENDING")
        self.assertEqual(self.again()["pending_diagnostic"], saved)
        self.assertEqual(self.results(), 0)

        def unavailable(method, path, **kwargs):
            if path == "/simulations/first":
                raise requests.ReadTimeout()
            return self.network(method, path, **kwargs)

        closed = self.finish(self.task, "unresolved")
        with database_scope(self.env) as db:
            observer = DatabaseGroups(SimulationStore(db.role("OBSERVER")), self.runtime, db.binding,
                                      transport=self.runtime.transport, account_namespace=self.runtime.account_namespace)
            with patch.object(self.client, "request", side_effect=unavailable):
                receipt = observer.observe_task(closed)
            self.assertEqual(receipt["pending_groups"], 1)
            self.assertNotIn("private platform detail", str(receipt))
            retained = self.current()["pending_diagnostic"]
            self.assertNotEqual(retained["evidence_id"], saved["evidence_id"])
            self.assertEqual(retained["missing_members"], [1])
            self.assertEqual(retained["children"][0]["read_error"], "SIMULATION_DIAGNOSTIC_UNAVAILABLE")
            self.assertEqual(retained["children"][1]["response"], self.reads["/simulations/second"])
            self.assertEqual(self.occupied(), 1)
            self.assertEqual(self.results(), 0)
            self.reads["/simulations/first"] = {"status": "COMPLETE", "alpha": "Z"}
            settled = observer.observe_task(closed)
            self.assertEqual(settled["progress"][0]["reason"], "SIMULATION_PLATFORM_FAILED")
            self.assertEqual(settled["pending_groups"], 0)
            self.assertIsNone(self.current()["pending_diagnostic"])
            self.assertEqual(self.occupied(), 0)
            self.assertEqual(len(self.posts), 1)

    def test_interrupted_child_diagnostic_publish_preserves_prior_referenced_evidence(self):
        self.children(parent="ERROR")
        with patch.object(SimulationStore, "settle", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaises(TaskStorageError):
                self.again()
        self.reopen()
        current = self.current()
        self.assertEqual(current["location"], "/simulations/one")
        self.assertEqual(current["attempt_status"], "SUBMITTED")
        self.assertEqual(current["pending_diagnostic"]["missing_members"], [2])
        self.assertEqual(current["pending_diagnostic"]["children"][0]["response"], self.reads["/simulations/first"])
        self.assertEqual(self.again()["attempt_status"], "TERMINAL_FAILURE")

    def test_invalid_child_locations_are_never_requested(self):
        self.children()
        self.reads["/simulations/one"]["children"][0] = "../wrong"
        with patch.object(self.client, "request", wraps=self.network) as send:
            with self.assertRaises(PlatformError):
                self.again()
            self.assertEqual(send.call_count, 1)
            self.reads["/simulations/one"]["status"] = "ERROR"
            pending = self.again()
            self.assertEqual(pending["attempt_status"], "SUBMITTED")
            self.assertEqual(pending["pending_diagnostic"]["missing_members"], [1])
            self.assertEqual([c.args[1] for c in send.call_args_list[1:]], ["/simulations/one", "/simulations/second"])
