"""guarded production boundary: no real BRAIN or paid model calls."""

from tests.runtime_fixture import query_resources
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from alpha_research.application import brain_driver as driver
from alpha_research.integrations.brain.gateway import Gateway, GatewayError
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.orchestration.admission.dispatch import (inspect_simulation_dispatch_gate,
)


class GuardedWireProtocolTests(unittest.TestCase):
    def test_guarded_protocol_shared_between_client_and_driver(self):
        from alpha_research.integrations.brain import guarded_protocol
        from alpha_research.integrations.brain import gateway
        from alpha_research.application import brain_driver as brain_driver
        self.assertIs(
            gateway.GUARDED_ORCHESTRATION_READS,
            brain_driver.GUARDED_ORCHESTRATION_READS,)
        self.assertIs(
            gateway.GUARDED_FORBIDDEN_CLAIMS,
            brain_driver.GUARDED_FORBIDDEN_CLAIMS)
        self.assertIs(
            gateway.guarded_request_allowed,
            guarded_protocol.guarded_request_allowed)
        self.assertIs(
            brain_driver.guarded_request_allowed,
            guarded_protocol.guarded_request_allowed,)

    def test_positively_allowlisted_reads_and_forged_grants(self):
        from alpha_research.integrations.brain.guarded_protocol import (
            guarded_request_allowed, GUARDED_ORCHESTRATION_READS,
            GUARDED_FORBIDDEN_CLAIMS,
        )
        self.assertEqual(len(GUARDED_ORCHESTRATION_READS), 8)
        for command in GUARDED_ORCHESTRATION_READS:
            self.assertTrue(guarded_request_allowed(command, {"alpha_id": "offline"}))
            for claim in GUARDED_FORBIDDEN_CLAIMS:
                with self.subTest(command=command, claim=claim):
                    self.assertFalse(guarded_request_allowed(
                        command, {claim: False}))
        for command in ("simulate_batch", "simulate_super", "tag_alpha",
                        "resume_simulation_batch", "set_case",
                        "future_mutation_not_reviewed", None, 5,):
            self.assertFalse(guarded_request_allowed(command, {}))


class GuardedGatewayTests(unittest.TestCase):
    def test_simulation_mutations_refused_before_driver(self):
        gateway = Gateway(orchestration_guarded=True)
        for command in (
            "simulate_batch", "simulate_super", "tag_alpha",
            "sync_backtest_cache", "resume_simulation_batch",
            "set_case", "future_mutation_not_in_whitelist",
        ):
            with self.subTest(command=command):
                with self.assertRaisesRegex(
                        GatewayError, "trusted live admission"):
                    gateway.call(command, allow=True, authorization_id="a" * 32)
        self.assertIsNone(gateway.proc)

    def test_guarded_driver_prevents_raw_simulation_injection(self):
        class FakeRuntime:
            def dispatch(self, command, params):
                raise AssertionError("forbidden command reached platform")
            def close(self):
                pass
        fake_stdin = io.StringIO(
            '{"cmd":"simulate_super","allow":true,"authorization_id":"foo"}\n'
            '{"cmd":"future_mutation_not_in_whitelist","allow":true}\n'
            '{"cmd":"shutdown"}\n')
        out = io.StringIO()
        with (patch.object(driver.sys, "argv",
                           ["driver.py", "--orchestration-guarded"]),
              patch.object(driver.sys, "stdin", fake_stdin),
              patch.object(driver.sys, "stdout", out),
              patch.object(driver, "build_platform_query", return_value=query_resources(FakeRuntime()),),):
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
            {"cmd": "simulate_super", "attempt_id": "a" * 64,
             "grant_id": "b" * 32, "permission_to_dispatch": True,
             "authorization_id": "c" * 32,},
            {"cmd": "resume_simulation_batch", "attempt_id": "a" * 64,
             "dispatch_authorized": True,},
            {"cmd": "shutdown"},
        ]
        stream = io.StringIO("".join(json.dumps(item) + "\n" for item in requests))
        output = io.StringIO()
        with (patch.object(driver.sys, "argv",
                           ["driver.py", "--orchestration-guarded"]),
              patch.object(driver.sys, "stdin", stream),
              patch.object(driver.sys, "stdout", output),
              patch.object(driver, "build_platform_query", return_value=query_resources(FakeRuntime()),),):
            result = driver.main()
        self.assertEqual(result, 0)
        responses = [json.loads(row) for row in output.getvalue().splitlines()]
        self.assertFalse(responses[1]["ok"])
        self.assertFalse(responses[2]["ok"])
        self.assertIn("admission", responses[1]["error"])
        self.assertEqual(calls, [])

    def test_guarded_gateway_rejects_grant_fields_on_reads(self):
        gateway = Gateway(orchestration_guarded=True)
        forged = (
            {"grant_id": "a" * 32},
            {"attempt_id": "b" * 64},
            {"permission_to_dispatch": True},
            {"dispatch_authorized": True},
            {"allow": True},
        )
        for params in forged:
            with self.subTest(params=params):
                with self.assertRaisesRegex(GatewayError, "untrusted execution claims"):
                    gateway.call("get_alpha_details", alpha_id="offline-alpha",
                                 **params)
        self.assertIsNone(gateway.proc)

    def test_guarded_driver_rejects_grant_fields_on_reads(self):
        calls = []

        class FakeRuntime:
            def dispatch(self, command, params):
                calls.append(command)
                return {"ok": "offline"}
            def close(self):
                pass

        requests = [
            {"cmd": "get_alpha_details", "alpha_id": "offline-alpha",
             "grant_id": "a" * 32,},
            {"cmd": "get_platform_setting_options",
             "permission_to_dispatch": True},
            {"cmd": "shutdown"},
        ]
        input_stream = io.StringIO(
            "".join(json.dumps(row) + "\n" for row in requests))
        output = io.StringIO()
        with (patch.object(driver.sys, "argv",
                           ["driver.py", "--orchestration-guarded"]),
              patch.object(driver.sys, "stdin", input_stream),
              patch.object(driver.sys, "stdout", output),
              patch.object(driver, "build_platform_query", return_value=query_resources(FakeRuntime()),),):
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
        input_stream = io.StringIO(
            '{"cmd":"get_platform_setting_options"}\n{"cmd":"shutdown"}\n')
        output = io.StringIO()
        with (patch.object(driver.sys, "argv",
                           ["driver.py", "--orchestration-guarded"]),
              patch.object(driver.sys, "stdin", input_stream),
              patch.object(driver.sys, "stdout", output),
              patch.object(driver, "build_platform_query", return_value=query_resources(FakeRuntime()),),):
            result = driver.main()
        self.assertEqual(result, 0)
        self.assertNotIn("sensitive-account-secret", output.getvalue())
        lines = [json.loads(x) for x in output.getvalue().splitlines()]
        self.assertFalse(lines[1]["ok"])

    def test_gateway_spawns_guarded_driver_flag(self):
        gateway = Gateway(driver_path=Path("fixture-driver.py"), environ={}, orchestration_guarded=True)
        class Pipe:
            def write(self, *args):
                pass
            def flush(self):
                pass
        class Process:
            stdin = Pipe()
        def fake_popen(command, **kwargs):
            self.assertIn("--orchestration-guarded", command)
            return Process()
        with patch("alpha_research.integrations.brain.gateway.subprocess.Popen",
                   side_effect=fake_popen,):
            gateway._read_response = lambda: {"ok": True, "stage": "ready"}
            gateway.start()


class GuardedDispatchAuditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.orchestrator = ControlTaskService(self.root)
        self.task = self.orchestrator.create(
            "super", {"objective": "offline no-live guard",
                      "region": "USA", "delay": 1, "universe": "TOP3000",},)
        self.policy = {"max_calls": 1, "max_reported_tokens": 1000,
                       "failover": "manual",}

    def test_audit_never_grants_execution(self):
        status = inspect_simulation_dispatch_gate(
            self.orchestrator, self.task["task_id"], self.policy)
        self.assertEqual(status["status"], "NOT_AUTHORIZED")
        self.assertFalse(status["permission_to_dispatch"])
        self.assertFalse(status["brain_simulation_authorized"])
        self.assertFalse(status["automatic_retry_allowed"])
        self.assertIn("TRUSTED_LIVE_GRANT_CONSUMER_NOT_IMPLEMENTED",
                      status["blockers"])
        self.assertFalse((self.root / "state" / "logs" / "model_budget").exists(),
                         "read-only audit must not create budget lock files",)

    def test_missing_model_budget_history_is_explicitly_not_provable(self):
        status = inspect_simulation_dispatch_gate(
            self.orchestrator, self.task["task_id"], self.policy)
        self.assertIn("RESEARCH_ID_NOT_BOUND", status["blockers"])
        research_id = self._bind_domain_research_for_audit()
        self.assertTrue(research_id.startswith("super:"))
        status = inspect_simulation_dispatch_gate(
            self.orchestrator, self.task["task_id"], self.policy)
        self.assertIn("MODEL_BUDGET_HISTORY_NOT_PROVABLE", status["blockers"])
        self.assertFalse(status["facts"]["model_budget"]["history_present"])
        self.assertFalse(status["permission_to_dispatch"])

    def test_stop_flag_blocks_dispatch_without_network(self):
        stop = self.root / "state" / "stop.flag"
        stop.parent.mkdir(parents=True, exist_ok=True)
        stop.write_text("stop", encoding="utf-8")
        status = inspect_simulation_dispatch_gate(
            self.orchestrator, self.task["task_id"], self.policy)
        self.assertIn("GLOBAL_STOP_SIGNAL_PRESENT", status["blockers"])


    def test_global_stop_dangling_symlink_blocks_readonly_admission(self):
        from alpha_research.orchestration.admission.audit import (audit_execution_admission,
        )
        stop = self.root / "state" / "stop.flag"
        stop.parent.mkdir(parents=True, exist_ok=True)
        try:
            stop.symlink_to(stop.with_name("missing-target"))
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation unavailable on this host")
        result = audit_execution_admission(
            self.orchestrator, self.task["task_id"], {},
            self.policy, config_source="offline_default",)
        self.assertEqual(result["status"], "NOT_AUTHORIZED")
        self.assertIn("GLOBAL_STOP_SIGNAL_PRESENT", result["blockers"])
        self.assertFalse(result["brain_simulation_authorized"])
        self.assertFalse(result["provider_invoked"])
        self.assertFalse(result["brain_invoked"])


    def _bind_domain_research_for_audit(self):
        task = self.orchestrator.tasks.load(self.task["task_id"])
        task = task.begin_step("validate").complete_step("validate", {"valid": True})
        self.orchestrator.tasks.save(task.begin_step("execute"))
        research_id = "super:" + "e" * 32
        self.orchestrator.bindings.bind_research_identity(
            self.task["task_id"], research_id)
        return research_id

    def test_structured_research_binding_reads_real_model_budget(self):
        research_id = self._bind_domain_research_for_audit()
        with patch(
            "alpha_research.orchestration.admission.dispatch.inspect_staged_simulation_attempt",
            return_value={"status": "STAGED_NO_DISPATCH",
                          "research_id": research_id},
        ):
            result = inspect_simulation_dispatch_gate(
                self.orchestrator, self.task["task_id"], self.policy)
        self.assertNotIn("RESEARCH_ID_NOT_BOUND", result["blockers"])
        self.assertNotIn("SIMULATION_RESEARCH_ID_MISMATCH", result["blockers"])
        self.assertEqual(result["facts"]["model_budget"]["attempts"], 0)
        self.assertIn("TASK_NOT_FRESH", result["blockers"])
        self.assertFalse(result["permission_to_dispatch"])

    def test_mismatched_staging_research_id_refuses_dispatch(self):
        self._bind_domain_research_for_audit()
        with patch(
            "alpha_research.orchestration.admission.dispatch.inspect_staged_simulation_attempt",
            return_value={"status": "STAGED_NO_DISPATCH",
                          "research_id": "super:" + "f" * 32,},
        ):
            result = inspect_simulation_dispatch_gate(
                self.orchestrator, self.task["task_id"], self.policy)
        self.assertIn("SIMULATION_RESEARCH_ID_MISMATCH", result["blockers"])
        self.assertFalse(result["permission_to_dispatch"])

    def test_completed_usage_above_old_thresholds_is_observational(self):
        from alpha_research.agents.governance import ModelCallLedger
        research_id = self._bind_domain_research_for_audit()
        ledger = ModelCallLedger(self.root / "state", self.policy)
        for call_id in ("first-completed", "second-completed"):
            ledger.reserve(research_id, call_id, task="offline-audit")
            ledger.settle(research_id, call_id, success=True, token_in=2000, token_out=100)
        record_path, _ = ledger._paths(research_id)
        original = record_path.read_bytes()
        with patch(
            "alpha_research.orchestration.admission.dispatch.inspect_staged_simulation_attempt",
            return_value={"status": "STAGED_NO_DISPATCH", "research_id": research_id},
        ):
            result = inspect_simulation_dispatch_gate(
                self.orchestrator, self.task["task_id"], self.policy)
        self.assertNotIn("MODEL_BUDGET_BLOCKED", result["blockers"])
        usage = result["facts"]["model_budget"]
        self.assertEqual(usage["attempts"], 2)
        self.assertFalse(usage["blocked"])
        self.assertEqual(usage["call_usage_mode"], "observe")
        self.assertEqual(usage["token_usage_mode"], "observe")
        self.assertIsNone(usage["model_call_limit"])
        self.assertIsNone(usage["reported_token_limit"])
        self.assertEqual(record_path.read_bytes(), original)
        # Usage accounting does not grant authority to dispatch simulations.
        self.assertFalse(result["permission_to_dispatch"])

    def test_unresolved_model_attempt_is_visible_and_blocks(self):
        from alpha_research.agents.governance import ModelCallLedger
        research_id = self._bind_domain_research_for_audit()
        ModelCallLedger(self.root / "state", self.policy).reserve(
            research_id, "test-inflight-model-attempt",
            task="offline-audit", role="research_lead",
            backend="registry:deepseek", backend_sha256="a" * 64,)
        with patch(
            "alpha_research.orchestration.admission.dispatch.inspect_staged_simulation_attempt",
            return_value={"status": "STAGED_NO_DISPATCH",
                          "research_id": research_id},
        ):
            result = inspect_simulation_dispatch_gate(
                self.orchestrator, self.task["task_id"], self.policy)
        self.assertIn("MODEL_ATTEMPT_RECONCILIATION_REQUIRED", result["blockers"])
        self.assertIn("MODEL_BUDGET_BLOCKED", result["blockers"])
        self.assertEqual(result["facts"]["model_budget"]["unresolved"], 1)
        self.assertFalse(result["provider_invoked"])
        self.assertFalse(result["brain_invoked"])



    def test_unknown_token_usage_is_not_treated_as_free(self):
        from alpha_research.agents.governance import ModelCallLedger
        research_id = self._bind_domain_research_for_audit()
        ledger = ModelCallLedger(self.root / "state", self.policy)
        ledger.reserve(
            research_id, "completed-unknown-tokens",
            task="offline-audit", role="research_lead",
            backend="registry:deepseek", backend_sha256="a" * 64,)
        ledger.settle(
            research_id, "completed-unknown-tokens", success=True,
            token_in=None, token_out=None,)
        with patch(
            "alpha_research.orchestration.admission.dispatch.inspect_staged_simulation_attempt",
            return_value={"status": "STAGED_NO_DISPATCH",
                          "research_id": research_id},
        ):
            result = inspect_simulation_dispatch_gate(
                self.orchestrator, self.task["task_id"], self.policy)
        self.assertIn("MODEL_USAGE_UNVERIFIED", result["blockers"])
        self.assertIn("MODEL_BUDGET_BLOCKED", result["blockers"])
        self.assertEqual(
            result["facts"]["model_budget"]["unknown_usage_attempts"], 1)
        self.assertFalse(result["permission_to_dispatch"])



if __name__ == "__main__":
    unittest.main()
