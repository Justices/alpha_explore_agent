"""Regression tests for runtime and admission owner capabilities."""

import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.orchestration.admission.service import AdmissionService
from alpha_research.qualification.policy import CandidatePolicy


class RuntimeOwnerContractTests(unittest.TestCase):
    def test_account_exposes_owned_runtime_capabilities(self):
        runtime = object.__new__(BrainAccountRuntime)
        client = SimpleNamespace(catalog_account="acct", replace_credentials=Mock())
        runtime.client = client
        runtime.allocator = SimpleNamespace(snapshot=lambda: {"allocations": {"task-1": 2}})
        runtime.closing = Event()
        runtime.executor = SimpleNamespace(submit=Mock(return_value="future"))

        self.assertEqual(runtime.catalog_account, "acct")
        credentials = {"username": "acct"}
        runtime.replace_credentials(credentials)
        client.replace_credentials.assert_called_once_with(credentials)
        self.assertEqual(runtime.allocation_snapshot(), {"allocations": {"task-1": 2}})
        self.assertTrue(runtime.has_task_allocation("task-1"))
        self.assertFalse(runtime.has_task_allocation("other"))
        self.assertFalse(runtime.is_closing())
        self.assertEqual(runtime.submit_background(str, "value"), "future")
        runtime.executor.submit.assert_called_once_with(str, "value")

    def test_admission_uses_runtime_owned_allocation_query(self):
        runtime = SimpleNamespace(has_task_allocation=lambda task_id: task_id == "active")
        admission = AdmissionService(runtime=runtime, tasks=None)
        self.assertTrue(admission.is_allocated("active"))
        self.assertFalse(admission.is_allocated("other"))

    def test_candidate_policy_exposes_gate_threshold_projection(self):
        policy = CandidatePolicy(SimpleNamespace(configuration={"gate": {"sharpe_min": 1.5}}))
        self.assertEqual(policy.gate_thresholds, {"sharpe_min": 1.5})


if __name__ == "__main__":
    unittest.main()
