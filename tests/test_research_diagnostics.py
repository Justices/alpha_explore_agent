"""Model evidence limits."""
import unittest



class DiagnosisInputTests(unittest.TestCase):
    def test_model_request_rejects_oversize_diagnostic_context(self):
        from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
        with self.assertRaisesRegex(ValueError, "context.*limit"):
            DecisionRequest.create("diagnose_failures", {"data": "中" * 100000},
                                   identity=DecisionIdentity.for_research("test"))
