"""Read-only projection of effective qualification limits."""

import unittest
from types import SimpleNamespace

from alpha_research.qualification.policy import CandidatePolicy


class PolicyProjectionTests(unittest.TestCase):
    def test_candidate_policy_exposes_gate_threshold_projection(self):
        policy = CandidatePolicy(SimpleNamespace(configuration={"gate": {"sharpe_min": 1.5}}))
        self.assertEqual(policy.gate_thresholds, {"sharpe_min": 1.5})
