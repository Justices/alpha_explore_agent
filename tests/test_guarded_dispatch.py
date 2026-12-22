"""guarded production boundary: no real BRAIN or paid model calls."""

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application import brain_driver as driver
from alpha_research.application.platform_query import PlatformQuery
from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase
from tests.runtime_fixture import query_resources


class GuardedWireProtocolTests(unittest.TestCase):
    def test_guarded_protocol_shared_between_client_and_driver(self):
        from alpha_research.application import brain_driver as brain_driver
        from alpha_research.integrations.brain import guarded_protocol

        self.assertIs(
            guarded_protocol.GUARDED_ORCHESTRATION_READS,
            brain_driver.GUARDED_ORCHESTRATION_READS,
        )
        self.assertIs(guarded_protocol.GUARDED_FORBIDDEN_CLAIMS, brain_driver.GUARDED_FORBIDDEN_CLAIMS)

        self.assertIs(
            brain_driver.guarded_request_allowed,
            guarded_protocol.guarded_request_allowed,
        )

    def test_positively_allowlisted_reads_and_forged_grants(self):
        from alpha_research.integrations.brain.guarded_protocol import (
            GUARDED_FORBIDDEN_CLAIMS,
            GUARDED_ORCHESTRATION_READS,
            guarded_request_allowed,
        )

        self.assertEqual(len(GUARDED_ORCHESTRATION_READS), 8)
        for command in GUARDED_ORCHESTRATION_READS:
            self.assertTrue(guarded_request_allowed(command, {"alpha_id": "offline"}))
            for claim in GUARDED_FORBIDDEN_CLAIMS:
                with self.subTest(command=command, claim=claim):
                    self.assertFalse(guarded_request_allowed(command, {claim: False}))
        for command in (
            "simulate_batch",
            "simulate_super",
            "tag_alpha",
            "resume_simulation_batch",
            "set_case",
            "future_mutation_not_reviewed",
            None,
            5,
        ):
            self.assertFalse(guarded_request_allowed(command, {}))


class GuardedGatewayTests(unittest.TestCase):
    def test_simulation_mutations_refused_before_driver(self):
        for command in (
            "simulate_batch",
            "simulate_canary_once",
            "simulate_super",
            "resume_simulation_batch",
        ):
            with self.assertRaises(ValueError):
                PlatformQuery(None).dispatch(command, {"allow": True})

    def test_guarded_driver_prevents_raw_simulation_injection(self):
        class FakeRuntime:
            def dispatch(self, command, params):
                raise AssertionError("forbidden command reached platform")

            def close(self):
                pass

        fake_stdin = io.StringIO(
            '{"cmd":"simulate_super","allow":true,"authorization_id":"foo"}\n'
            '{"cmd":"future_mutation_not_in_whitelist","allow":true}\n'
            '{"cmd":"shutdown"}\n'
        )
        out = io.StringIO()
        with (
            patch.object(driver.sys, "argv", ["driver.py", "--orchestration-guarded"]),
            patch.object(driver.sys, "stdin", fake_stdin),
            patch.object(driver.sys, "stdout", out),
            patch.object(
                driver,
                "build_platform_query",
                return_value=query_resources(FakeRuntime()),
            ),
        ):
            rc = driver.main()
        self.assertEqual(rc, 0)
        responses = [json.loads(row) for row in out.getvalue().splitlines()]
        self.assertFalse(responses[1]["ok"])
        self.assertIn("admission", responses[1]["error"])
        self.assertFalse(responses[2]["ok"])

    def test_raw_driver_rejects_forged_predispatch_escrow(self):
        calls = []

        class FakeRuntime:
            def dispatch(self, command, params):
                calls.append(command)
                raise AssertionError("BRAIN mutation crossed guarded boundary")

            def close(self):
                pass

        requests = [
            {
                "cmd": "simulate_super",
                "attempt_id": "a" * 64,
                "grant_id": "b" * 32,
                "permission_to_dispatch": True,
                "authorization_id": "c" * 32,
            },
            {
                "cmd": "resume_simulation_batch",
                "attempt_id": "a" * 64,
                "dispatch_authorized": True,
            },
            {"cmd": "shutdown"},
        ]
        stream = io.StringIO("".join(json.dumps(item) + "\n" for item in requests))
        output = io.StringIO()
        with (
            patch.object(driver.sys, "argv", ["driver.py", "--orchestration-guarded"]),
            patch.object(driver.sys, "stdin", stream),
            patch.object(driver.sys, "stdout", output),
            patch.object(
                driver,
                "build_platform_query",
                return_value=query_resources(FakeRuntime()),
            ),
        ):
            result = driver.main()
        self.assertEqual(result, 0)
        responses = [json.loads(row) for row in output.getvalue().splitlines()]
        self.assertFalse(responses[1]["ok"])
        self.assertFalse(responses[2]["ok"])
        self.assertIn("admission", responses[1]["error"])
        self.assertEqual(calls, [])

    def test_guarded_gateway_rejects_grant_fields_on_reads(self):
        from alpha_research.integrations.brain.guarded_protocol import (
            guarded_request_allowed,
        )

        for key in ("grant_id", "attempt_id", "permission_to_dispatch", "dispatch_authorized", "allow"):
            self.assertFalse(
                guarded_request_allowed("get_alpha_details", {"alpha_id": "offline", key: True})
            )

    def test_guarded_driver_rejects_grant_fields_on_reads(self):
        calls = []

        class FakeRuntime:
            def dispatch(self, command, params):
                calls.append(command)
                return {"ok": "offline"}

            def close(self):
                pass

        requests = [
            {
                "cmd": "get_alpha_details",
                "alpha_id": "offline-alpha",
                "grant_id": "a" * 32,
            },
            {"cmd": "get_platform_setting_options", "permission_to_dispatch": True},
            {"cmd": "shutdown"},
        ]
        input_stream = io.StringIO("".join(json.dumps(row) + "\n" for row in requests))
        output = io.StringIO()
        with (
            patch.object(driver.sys, "argv", ["driver.py", "--orchestration-guarded"]),
            patch.object(driver.sys, "stdin", input_stream),
            patch.object(driver.sys, "stdout", output),
            patch.object(
                driver,
                "build_platform_query",
                return_value=query_resources(FakeRuntime()),
            ),
        ):
            self.assertEqual(driver.main(), 0)
        responses = [json.loads(row) for row in output.getvalue().splitlines()]
        self.assertFalse(responses[1]["ok"])
        self.assertFalse(responses[2]["ok"])
        self.assertIn("untrusted orchestration", responses[1]["error"])
        self.assertEqual(calls, [])

    def test_guarded_driver_redacts_provider_exception(self):
        class FakeRuntime:
            def dispatch(self, command, params):
                raise RuntimeError("sensitive-account-secret")

            def close(self):
                pass

        input_stream = io.StringIO('{"cmd":"get_platform_setting_options"}\n{"cmd":"shutdown"}\n')
        output = io.StringIO()
        with (
            patch.object(driver.sys, "argv", ["driver.py", "--orchestration-guarded"]),
            patch.object(driver.sys, "stdin", input_stream),
            patch.object(driver.sys, "stdout", output),
            patch.object(
                driver,
                "build_platform_query",
                return_value=query_resources(FakeRuntime()),
            ),
        ):
            result = driver.main()
        self.assertEqual(result, 0)
        self.assertNotIn("sensitive-account-secret", output.getvalue())
        lines = [json.loads(x) for x in output.getvalue().splitlines()]
        self.assertFalse(lines[1]["ok"])

    def test_gateway_spawns_guarded_driver_flag(self):
        with (
            patch.object(
                driver.sys, "argv", ["driver.py", "--orchestration-guarded", "--research-catalog"]
            ),
            patch.object(driver, "build_platform_query") as factory,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(driver.main(), 2)
            factory.assert_not_called()


class GuardedDispatchAuditTests(ModelCase):
    def test_audit_never_grants_execution(self):
        self.route()
        self.replay()
        self.assertEqual(self.sql("SELECT count(*) FROM ar.simulation_intent WHERE account_id=%s"), 0)

    def test_missing_model_budget_history_is_explicitly_not_provable(self):
        self.route()
        self.assertEqual(self.totals()["calls"], 0)
        with self.assertRaises(TaskStorageError):
            self.model.lookup(self.grant.research_id, "missing")

    def test_stop_flag_blocks_dispatch_without_network(self):
        self.route()
        self.writer.stop(self.task, reason="stop before model")
        with self.assertRaises(TaskStorageError):
            self.reserve()
        self.assertEqual(self.totals()["calls"], 0)

    def test_stop_blocks_model_reservation_on_reopen(self):
        self.route()
        self.writer.stop(self.task, reason="global stop")
        with self.assertRaises(TaskStorageError):
            self.reserve(model=self.reopen())

    def test_structured_research_binding_reads_real_model_budget(self):
        self.route()
        self.replay()
        self.assertEqual(self.totals()["reported_input"], 7)

    def test_completed_usage_above_old_thresholds_is_observational(self):
        self.corrected(self.usage_proof())

    def test_unresolved_model_attempt_is_visible_and_blocks(self):
        self.route()
        self.assertEqual(self.interrupted(confirm=True)["status"], "UNKNOWN")

    def test_unknown_token_usage_is_not_treated_as_free(self):
        self.route()
        self.replay(response=ProviderResponse.create({"selection": ["z"]}))
        self.assertGreater(self.totals()["incomplete_usage"], 0)


if __name__ == "__main__":
    unittest.main()
