"""Pure shared contract tests, no live calls or credentials."""
import unittest

from alpha_research.orchestration.release.contracts import BILLING_STATUSES
from alpha_research.orchestration.release.contracts import BRAIN_STATUSES
from alpha_research.orchestration.release.contracts import CANARY_STATUSES
from alpha_research.orchestration.release.contracts import PROVIDER_HOSTNAMES
from alpha_research.orchestration.release.contracts import brain_read_status
from alpha_research.orchestration.release.contracts import canary_status


class ContractTests(unittest.TestCase):
    def test_brain_all_six_state_combinations(self):
        expected = {
            (False, "ARMED"): "RELEASE_BRAIN_READ_SCOPE_DENIED",
            (False, "STOPPED"): "RELEASE_BRAIN_READ_SCOPE_DENIED",
            (False, "NOT_SUPPLIED"): "RELEASE_BRAIN_READ_SCOPE_DENIED",
            (True, "ARMED"): "RELEASE_BRAIN_READ_FRAME_AUDITED_NO_LIVE",
            (True, "STOPPED"): "RELEASE_BRAIN_READ_STOP_LATCHED",
            (True, "NOT_SUPPLIED"): "RELEASE_BRAIN_READ_MONITOR_UNAVAILABLE",
        }
        for args, status in expected.items():
            with self.subTest(args=args):
                self.assertEqual(brain_read_status(*args), status)
                self.assertIn(status, BRAIN_STATUSES)

    def test_canary_stop_precedes_healthy_report(self):
        for stopped in (True, False):
            for required in (True, False):
                status = canary_status(stopped, required)
                self.assertIn(status, CANARY_STATUSES)
                if stopped:
                    self.assertEqual(status, "RELEASE_CANARY_STOP_ALREADY_LATCHED")

    def test_provider_and_invoice_vocabularies(self):
        self.assertEqual(len(PROVIDER_HOSTNAMES), 3)
        self.assertEqual(BILLING_STATUSES, {
            "RELEASE_INVOICE_MATCHED_UNTRUSTED_INPUT", "RELEASE_RECONCILIATION_REQUIRED",
        })


if __name__ == "__main__":
    unittest.main()
