"""BRAIN session and correlation checks."""

from unittest import TestCase
from unittest.mock import patch

from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError
from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
from tests.audit_case import AuditCase


class BrainSessionTests(AuditCase):

    def test_read_only_session_failure_is_returned_without_retry(self):
        with patch.object(
            self.client, "request", side_effect=PlatformNetworkError("NETWORK_READ_UNAVAILABLE")
        ) as send:
            with self.assertRaises(PlatformError):
                self.runtime.alpha("AA")
            send.assert_called_once()

    def test_expired_session_never_reposts_simulation(self):
        self.loss(status=401)
        self.assertEqual(self.attempts(), 1)

    def test_correlation_fails_closed_without_alpha_state(self):
        self.observed(checks=None)
        result = self.runtime.qualification(self.record, 0, 0.7, [])
        self.assertEqual(result["expected_pairwise_ids"], [])
        self.assertNotIn("correlations", result)
        self.assertNotIn("checked_at", result["evidence_refs"])

    def test_correlation_rejects_state_label_without_ra_evidence(self):
        self.observed(checks="PENDING")
        with patch.object(AlphaAuditReader, "check_platform") as remote:
            self.runtime.qualification(self.record, 0, 0.7, [])
            remote.assert_not_called()

    def test_platform_correlation_requires_local_self_prefilter(self):
        self.observed()
        with (
            patch.object(AlphaAuditReader, "check_local", return_value={}),
            patch.object(AlphaAuditReader, "check_platform") as remote,
        ):
            self.runtime.qualification(self.record, 0, 0.7, [])
            remote.assert_not_called()

    def test_account_close_is_idempotent(self):
        self.runtime.close()
        self.assertTrue(self.runtime.is_closing())
        self.runtime.close()
        self.assertTrue(self.runtime.is_closing())


class NetworkDiagnosticTests(TestCase):
    def test_network_code_is_safe_and_actionable(self):

        error = PlatformNetworkError("NETWORK_READ_UNAVAILABLE")
        self.assertEqual(error.recovery_code, "NETWORK_READ_UNAVAILABLE")
        self.assertNotIn("password", str(error))
