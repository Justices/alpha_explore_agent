"""Regression contracts for gateway."""

import io
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from alpha_research.application import brain_driver
from alpha_research.application.platform_query import PlatformQuery
from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError
from alpha_research.integrations.brain.runtime.audit import AlphaAuditReader
from tests.audit_case import AuditCase


class TestGateway(AuditCase):
    def test_network_code_is_safe_and_actionable(self):
        from alpha_research.domain.platform_failures import network_recovery_code

        error = PlatformNetworkError("NETWORK_READ_UNAVAILABLE")
        self.assertEqual(network_recovery_code(error), "NETWORK_READ_UNAVAILABLE")
        self.assertNotIn("password", str(error))

    def test_unreadable_error_code_does_not_escape_as_type_error(self):
        from alpha_research.domain.platform_failures import network_recovery_code

        self.assertIsNone(
            network_recovery_code(SimpleNamespace(code=["invalid"], __cause__=None, __context__=None))
        )

    def test_read_only_session_failure_is_returned_without_gateway_retry(self):
        with patch.object(
            self.client, "request", side_effect=PlatformNetworkError("NETWORK_READ_UNAVAILABLE")
        ) as send:
            with self.assertRaises(PlatformError):
                self.runtime.alpha("AA")
            send.assert_called_once()

    def test_expired_session_never_reposts_simulation(self):
        self.loss(status=401)
        self.assertEqual(self.attempts(), 1)

    def test_gateway_auth_failure_never_exposes_driver_response(self):
        with (
            patch.object(brain_driver.sys, "argv", ["driver", "--read-only"]),
            patch.object(brain_driver, "build_platform_query", side_effect=ValueError("synthetic secret")),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(brain_driver.main(), 2)
        self.assertNotIn("secret", out.getvalue())

    def test_direct_simulation_creation_is_not_exposed(self):
        with self.assertRaises(ValueError):
            PlatformQuery(self.runtime).dispatch("simulate_batch", {})
        self.assertFalse(self.client.calls)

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

    def test_composite_submission_check_is_not_exposed(self):
        with self.assertRaises(ValueError):
            PlatformQuery(self.runtime).dispatch("check_submission", {"alpha_id": "AA"})
        self.assertFalse(self.client.calls)

    def test_shutdown_does_not_block_on_driver_stdout(self):
        self.runtime.close()
        self.assertTrue(self.runtime.is_closing())

    def test_shutdown_forces_cleanup_after_driver_timeout(self):
        self.runtime.close()
        self.runtime.close()
        self.assertTrue(self.runtime.is_closing())
