"""Regression contracts for simulation failure diagnostics."""


from unittest.mock import patch

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.state.postgresql.simulations import SimulationStore
from tests.simulation_case import SimulationCase


class SimulationFailureDiagnosticsTests(SimulationCase):
    def test_resource_failure_reads_children_and_persists_original_evidence(self):
        self.children(second="ERROR")
        self.reads["/simulations/second"]["message"]="resource limit"
        self.assertEqual(self.again()["observation"]["member_responses"][1]["message"],"resource limit")

    def test_remote_error_text_is_saved_but_not_transmitted_as_ui_message(self):
        packet=self.terminal("untrusted remote error")
        self.assertIn("untrusted remote error",str(packet["observation"]))
        self.assertNotIn("untrusted remote error",str(self.queue()))

    def test_unreadable_child_does_not_erase_known_parent_failure(self):
        self.children(parent="ERROR")
        self.reads["/simulations/first"]={"status":"RUNNING"}
        self.assertEqual(self.again()["attempt_status"],"SUBMITTED")
        self.assertEqual(self.results(),0)

    def test_child_failure_collects_siblings_when_parent_has_completed(self):
        self.children()
        self.assertEqual(self.again()["attempt_status"],"TERMINAL_FAILURE")
        self.assertEqual(len(self.current()["observation"]["members"]),2)

    def test_interrupted_child_diagnostic_publish_preserves_prior_referenced_evidence(self):
        self.children()
        with patch.object(SimulationStore,"settle",side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaises(TaskStorageError):
                self.again()
        self.assertEqual(self.current()["location"],"/simulations/one")
        self.assertEqual(self.again()["attempt_status"],"TERMINAL_FAILURE")

    def test_invalid_child_locations_are_never_requested(self):
        self.children()
        self.reads["/simulations/one"]["children"][0]="../wrong"
        with patch.object(self.client,"request",wraps=self.network) as send:
            with self.assertRaises(PlatformError):
                self.again()
            self.assertEqual(send.call_count,1)

    def test_driver_and_gateway_keep_only_safe_failure_code(self):
        from alpha_research.domain.platform_failures import SIMULATION_FAILURE_MESSAGES
        self.assertIn("SIMULATION_PLATFORM_FAILED",SIMULATION_FAILURE_MESSAGES)
        self.assertIn("SIMULATION_RESOURCE_LIMIT",SIMULATION_FAILURE_MESSAGES)
        self.assertNotIn("secret",str(self.terminal("secret")["attempt_status"]))

    def test_shared_service_preserves_safe_terminal_failure_code(self):
        self.terminal("platform failure")
        self.reopen()
        self.assertEqual(self.current()["attempt_status"],"TERMINAL_FAILURE")
        self.assertEqual(self.queue()["unresolved"],0)


class SimulationFailureResumeTests(SimulationCase):
    def test_terminal_failure_resume_releases_capacity_without_success_or_repost(self):
        failed=self.terminal()
        self.refuse(failed)
        self.assertEqual(self.attempts(),1)
        self.assertEqual(self.results(),0)
