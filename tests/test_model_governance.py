"""Regression contracts for model governance."""


import json
import sys
from pathlib import Path

from alpha_research.agents.doctor import check_registered_roles
from alpha_research.agents.governance import ModelBudgetError, validate_policy
from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.agents.registry import (
    bundled_registry_path,
    load_registry,
    select_registered_backends,
)
from alpha_research.domain.task_execution import TaskStorageError
from tests.model_case import ModelCase

ROOT = Path(__file__).resolve().parent.parent


POLICY = {"max_calls": 2, "max_reported_tokens": 20, "failover": "manual"}


def _selected(lead="codex", executor="glm"):
    profile = json.loads(
        (ROOT / "alpha_research" / "agents" / "role_profile.json").read_text(
            encoding="utf-8"
        )
    )
    return select_registered_backends(
        profile,
        load_registry(bundled_registry_path()),
        assignments={"research_lead": lead, "research_executor": executor},
    )


class ModelDoctorTests(ModelCase):
    def test_reports_local_cli_and_credentials_without_remote_calls(self):
        result = check_registered_roles(
            _selected(),
            environ={"ZAI_API_KEY": "unprinted-secret"},
            which=lambda executable, **kw: sys.executable
            if executable in {"codex", "codex.exe"}
            else None,
            sdk_present=lambda: False,
        )
        self.assertEqual(result["status"], "READY_LOCAL")
        self.assertTrue(result["roles"]["research_lead"]["ready_local"])
        self.assertTrue(result["roles"]["research_executor"]["ready_local"])
        self.assertFalse(result["provider_invoked"])
        self.assertFalse(result["brain_invoked"])
        self.assertFalse(result["remote_health_verified"])
        self.assertNotIn("unprinted-secret", json.dumps(result))

    def test_missing_executable_and_key_block_locally(self):
        result = check_registered_roles(
            _selected(),
            environ={},
            which=lambda executable, **kw: None,
            sdk_present=lambda: False,
        )
        self.assertEqual(result["status"], "BLOCKED_LOCAL")
        self.assertFalse(result["roles"]["research_lead"]["ready_local"])
        self.assertFalse(result["roles"]["research_executor"]["ready_local"])

    def test_sdk_ready_only_with_package_and_environment(self):
        result = check_registered_roles(
            _selected(lead="antigravity", executor="kimi"),
            environ={"GEMINI_API_KEY": "fixture"},
            sdk_present=lambda: True,
        )
        self.assertFalse(result["roles"]["research_executor"]["ready_local"])
        self.assertTrue(result["roles"]["research_lead"]["ready_local"])
        self.assertEqual(result["status"], "BLOCKED_LOCAL")

    def test_cli_doctor_never_calls_provider_or_brain(self):
        import json
        from unittest.mock import patch

        from tests.test_postgresql_catalog import _cli
        with patch("alpha_research.agents.doctor.shutil.which", return_value=None), patch("subprocess.run", side_effect=AssertionError):
            code, out, err = _cli(self.root, "--lead", "codex", "--executor", "glm", "models", "doctor")
        self.assertEqual(code, 2, err)
        self.assertFalse(json.loads(out)["provider_invoked"])


class ModelLedgerTests(ModelCase):
    def test_default_token_usage_is_observational_above_old_threshold(self):
        self.route()
        self.model.settle(self.reserve(), response=ProviderResponse.create({}, usage={"input_tokens": 700000, "output_tokens": 300000}))
        self.assertEqual(self.cli("budget")["reported_tokens"], 1000000)
        self.assertTrue(self.reserve("second")["new_reservation"])

    def test_legacy_numeric_policy_does_not_opt_in_to_a_token_limit(self):
        from alpha_research.agents.governance import ModelCallPolicy
        from tests.database_case import POLICY
        policy = ModelCallPolicy(POLICY)
        self.assertEqual(policy.token_usage_mode,"observe")
        self.assertIsNone(policy.reported_token_limit)

    def test_attempt_statistics_survive_restart_without_limiting_new_calls(self):
        self.route()
        for i in range(11):
            self.reopen().settle(self.reserve(str(i)), response=self.response)
        self.assertEqual(self.cli("budget")["attempts"], 11)

    def test_legacy_token_enforcement_flag_does_not_block_next_attempt(self):
        from tests.database_case import POLICY
        self.route(policy=dict(POLICY, enforce_reported_token_limit=True, max_reported_tokens=1))
        self.replay()
        self.assertFalse(self.cli("budget")["blocked"])
        self.assertTrue(self.reserve("second")["new_reservation"])

    def test_crash_intent_requires_explicit_reconciliation(self):
        self.route()
        self.interrupted()
        self.assertEqual(self.cli("budget")["in_flight"], 1)

    def test_tampered_ledger_and_changed_policy_are_rejected(self):
        self.route()
        self.forged("reservation_no", 10, pending=True)

    def test_dangling_budget_ledger_symlink_is_not_empty_history(self):
        self.route()
        self.forged("call_id", "unbound", pending=True)

    def test_budget_ledger_symlinked_parent_refused_read_only(self):
        self.route()
        peer = self.competing_account()
        ticket = self.reserve()
        with self.assertRaises(TaskStorageError):
            peer.model.read(ticket)
        self.assertEqual(self.totals()["in_flight"], 1)

    def test_automatic_failover_policy_is_disallowed(self):
        with self.assertRaisesRegex(ModelBudgetError, "automatic model failover"):
            validate_policy(dict(POLICY, failover="automatic"))
        for invalid in (True, 0, -1, 10_000_001):
            with self.assertRaises(ModelBudgetError):
                validate_policy(dict(POLICY, max_calls=invalid))

    def test_same_user_can_run_separate_research_ids(self):
        self.route()
        peer = self.competing_account()
        self.assertNotEqual(self.reserve()["call_id"], peer.reserve()["call_id"])

    def test_recorder_counts_calls_before_model_execution(self):
        self.route()
        def provider(request, call_id):
            self.assertEqual(self.totals()["in_flight"], 1)
            return self.response
        self.invoke(provider)
        self.assertEqual(self.totals()["in_flight"], 0)

    def test_recorder_counts_error_as_attempt_not_retry(self):
        self.route()
        ticket = self.reserve()
        self.model.settle(ticket, error_code="SDK_FAILURE")
        self.assertFalse(self.reserve()["new_reservation"])
        self.assertEqual(self.totals()["failed"], 1)

    def test_batch_replay_does_not_consume_another_call(self):
        self.route()
        self.replay(times=5)
        self.assertEqual(self.cli("budget")["attempts"],1)

    def test_role_model_identity_pinned_across_calls_and_restart(self):
        self.route()
        self.replay()
        with self.assertRaises(TaskStorageError):
            self.reserve("second", model=self.reopen(dict(self.config, model_version=2)))

    def test_unknown_outcome_is_not_mislabeled_as_failure_or_retried(self):
        self.route()
        self.interrupted(confirm=True)
        self.assertEqual((self.totals()["failed"],self.totals()["unknown"]), (0,1))

    def test_acknowledgement_keeps_the_unknown_call_blocked(self):
        self.route()
        ticket = self.reserve()
        self.finish(self.writer.stop(self.task, reason="stop"),"stopped")
        self.cli("acknowledge-unknown","--call-id",ticket["call_id"],"--reason","Lost connection")
        self.assertTrue(self.cli("budget")["blocked"])

    def test_models_budget_cli_does_not_consume_a_file_ledger(self):
        self.route()
        self.replay()
        self.assertEqual(self.cli("budget")["reported_tokens"],9)
        self.assertEqual(list(self.root.iterdir()), [])
