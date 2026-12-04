"""local-only readiness and model-free platform planning contracts.

No fixtures here open model, CLI agent, BRAIN or external HTTP connections.
"""
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from alpha_research import cli as entry
from alpha_research.preflight import local_preflight
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.application.task_configuration import (
    checked_selection, listed_models, registry_path, research_config_path,
)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = self.root / "config" / "nastu_quant.json"
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text(json.dumps({
            "model_governance": {
                "max_calls": 5, "max_reported_tokens": 1000,
                "failover": "manual",
            },
        }), encoding="utf-8")
        self.arguments = ["--state-root", str(self.root)]

    def test_registered_choices_are_public_metadata_without_secrets(self):
        entries = listed_models(self.arguments, self.root)
        names = {row["id"] for row in entries["entries"]}
        self.assertTrue({"codex", "glm", "kimi", "deepseek"} <= names)
        self.assertFalse(entries["provider_invoked"])
        self.assertNotIn("offline-secret", json.dumps(entries))

    def test_launch_rejects_missing_or_unknown_roles_before_side_effect(self):
        for selection in ({}, {"lead": "glm"},
                          {"lead": "unknown", "executor": "kimi"},
                          {"lead": "glm", "executor": "unknown"},
                          {"lead": "../injection", "executor": "kimi"}):
            with self.subTest(selection=selection):
                with self.assertRaises(ValueError):
                    checked_selection(selection, self.arguments, self.root)

    def test_api_credentials_must_be_local_but_are_never_exposed(self):
        with patch.dict(os.environ, {"ZAI_API_KEY": "offline-secret",
                                     "MOONSHOT_API_KEY": "offline-secret"}):
            ready = checked_selection(
                {"lead": "glm", "executor": "kimi"}, self.arguments, self.root)
        self.assertEqual(ready["lead"], "glm")
        self.assertEqual(ready["executor"], "kimi")
        self.assertEqual(len(ready["profile_sha256"]), 64)
        self.assertNotIn("offline-secret", json.dumps(ready))
        with patch.dict(os.environ, {"ZAI_API_KEY": "", "MOONSHOT_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "本地条件"):
                checked_selection(
                    {"lead": "glm", "executor": "kimi"},
                    self.arguments, self.root)

    def test_explicit_registry_overrides_state_root_and_changes_fingerprint(self):
        baseline = listed_models(self.arguments, self.root)
        self.assertTrue(baseline["entries"])
        source = registry_path(self.arguments, self.root)
        customized = json.loads(source.read_text(encoding="utf-8"))
        altered = self.root / "custom-registry.json"
        altered.write_text(json.dumps(customized), encoding="utf-8")
        with patch.dict(os.environ, {"ZAI_API_KEY": "offline",
                                     "MOONSHOT_API_KEY": "offline"}):
            before = checked_selection(
                {"lead": "glm", "executor": "kimi"}, self.arguments, self.root)
            customized["entries"]["glm"]["model"] = "glm-offline-fixture-new"
            altered.write_text(json.dumps(customized), encoding="utf-8")
            new_args = [*self.arguments, "--registry", str(altered)]
            after = checked_selection(
                {"lead": "glm", "executor": "kimi"}, new_args, self.root)
        self.assertNotEqual(before["profile_sha256"], after["profile_sha256"])
        self.assertEqual(registry_path(new_args, self.root), altered.resolve())
        self.assertEqual(research_config_path(new_args, self.root), self.cfg)

    def test_model_free_planning_skips_both_model_registry_and_client(self):
        # Deliberately invalid model profile and missing registry should not
        # block safe platform planning, while the actual gateway is mocked.
        self.cfg.write_text(json.dumps({"model": {"provider": "bogus"}}),
                            encoding="utf-8")
        commands = (
            ["plan-regular", "--region", "CHN"],
            ["plan-super", "--region", "CHN", "--objective", "scope"],
            ["plan-optimization", "--alpha-id", "A1"],
        )
        for arguments in commands:
            with self.subTest(arguments=arguments):
                with patch.object(entry, "Gateway") as gateway, patch.object(
                    entry, "build_model_runtime",
                    side_effect=AssertionError("model should not be created")
                ), patch(
                    "alpha_research.application.planning.ResearchPlanner.plan",
                    return_value={"status": "planned"}
                ) as dispatch, redirect_stdout(StringIO()):
                    code = entry.main([
                        *self.arguments, "--registry", str(self.root / "missing.json"),
                        *arguments,
                    ])
                self.assertEqual(code, 0)
                gateway.return_value.start.assert_called_once()
                dispatch.assert_called_once()
                self.assertEqual(dispatch.call_args.args[0], arguments[0])

    def test_combined_preflight_checks_config_models_and_brain_file_offline(self):
        config = {
            "scope": {"region": None},
            "auth": {"mode": "auto", "credential_env": "BRAIN_CREDENTIALS_FILE"},
            "model_governance": {
                "max_calls": 5, "max_reported_tokens": 1000,
                "failover": "manual",
            },
        }
        self.cfg.write_text(json.dumps(config), encoding="utf-8")
        credentials = self.root / "credentials.json"
        credentials.write_text(json.dumps({
            "email": "offline@example.invalid", "password": "offline-secret",
        }), encoding="utf-8")
        output = StringIO()
        with patch.dict(os.environ, {
            "ZAI_API_KEY": "offline-model-secret",
            "MOONSHOT_API_KEY": "offline-model-secret",
            "BRAIN_CREDENTIALS_FILE": str(credentials),
        }), patch.object(entry, "Gateway") as gateway, patch.object(
            entry, "build_model_runtime",
            side_effect=AssertionError("no provider invocation allowed"),
        ), redirect_stdout(output):
            code = entry.main([
                *self.arguments, "--lead", "glm", "--executor", "kimi",
                "preflight", "--region", "CHN",
            ])
        self.assertEqual(code, 0)
        gateway.assert_not_called()
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "READY_LOCAL")
        self.assertEqual(report["scope"], "READY_LOCAL")
        self.assertEqual(report["brain_credentials"], "READY_LOCAL")
        self.assertEqual(report["models"], "READY_LOCAL")
        self.assertFalse(report["model_invoked"])
        self.assertFalse(report["brain_invoked"])
        self.assertFalse(report["simulation_authorized"])
        self.assertNotIn("offline-secret", output.getvalue())
        self.assertNotIn("offline@example.invalid", output.getvalue())

    def test_combined_preflight_blocks_missing_or_conflicting_prerequisites(self):
        self.cfg.write_text(json.dumps({"scope": {"region": "CHN"}}),
                            encoding="utf-8")
        output = StringIO()
        with patch.dict(os.environ, {
            "ZAI_API_KEY": "", "MOONSHOT_API_KEY": "",
            "BRAIN_CREDENTIALS_FILE": "",
        }), patch.object(entry, "Gateway") as gateway, redirect_stdout(output):
            code = entry.main([
                *self.arguments, "--lead", "glm", "--executor", "kimi",
                "preflight", "--region", "EUR",
            ])
        self.assertEqual(code, 2)
        gateway.assert_not_called()
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "BLOCKED_LOCAL")
        self.assertEqual(report["scope"], "BLOCKED")
        self.assertEqual(report["brain_credentials"], "BLOCKED")
        self.assertEqual(report["models"], "BLOCKED_LOCAL")

    def test_combined_preflight_does_not_accept_malformed_brain_credentials(self):
        self.cfg.write_text(json.dumps({"scope": {"region": "CHN"}}),
                            encoding="utf-8")
        credentials = self.root / "credentials.json"
        credentials.write_text('{"email":"offline@example.invalid"}',
                               encoding="utf-8")
        output = StringIO()
        with patch.dict(os.environ, {
            "ZAI_API_KEY": "offline", "MOONSHOT_API_KEY": "offline",
            "BRAIN_CREDENTIALS_FILE": str(credentials),
        }), redirect_stdout(output):
            code = entry.main([
                *self.arguments, "--lead", "glm", "--executor", "kimi",
                "preflight",
            ])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output.getvalue())["brain_credentials"],
                         "BLOCKED")

    def test_workbench_initializes_missing_default_and_preserves_cli_digest(self):
        self.cfg.unlink()
        environment = {"ZAI_API_KEY": "offline-key", "MOONSHOT_API_KEY": "offline-key"}
        with patch.dict(os.environ, environment):
            selected = checked_selection(
                {"lead": "glm", "executor": "kimi"}, self.arguments, self.root)
        self.assertTrue(self.cfg.is_file())
        persisted = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(persisted["model_governance"], DEFAULT_CONFIG["model_governance"])
        report = local_preflight(
            self.cfg, registry_path(self.arguments, self.root),
            lead="glm", executor="kimi", region="USA", environment=environment)
        self.assertEqual(selected["profile_sha256"], report["profile_sha256"])

    def test_workbench_does_not_create_missing_custom_config(self):
        custom = self.root / "missing-custom.json"
        with self.assertRaisesRegex(ValueError, "指定的研究配置文件不存在"):
            checked_selection({"lead": "glm", "executor": "kimi"},
                              [*self.arguments, "--config", str(custom)], self.root)
        self.assertFalse(custom.exists())

    def test_workbench_rejects_invalid_scope_without_overwriting(self):
        original = '{"scope":{"unexpected":true}}'
        self.cfg.write_text(original, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "研究配置无法初始化或读取"):
            checked_selection({"lead": "glm", "executor": "kimi"},
                              self.arguments, self.root)
        self.assertEqual(self.cfg.read_text(encoding="utf-8"), original)

    def test_workbench_and_cli_preflight_share_the_same_role_profile_digest(self):
        environment = {"ZAI_API_KEY": "offline-key", "MOONSHOT_API_KEY": "offline-key"}
        with patch.dict(os.environ, environment):
            workbench = checked_selection(
                {"lead": "glm", "executor": "kimi"}, self.arguments, self.root)
        cli_report = local_preflight(
            self.cfg, registry_path(self.arguments, self.root),
            lead="glm", executor="kimi", region="CHN",
            environment=environment)
        self.assertEqual(workbench["profile_sha256"],
                         cli_report["profile_sha256"])
        self.assertEqual(cli_report["models"], "READY_LOCAL")
        self.assertFalse(cli_report["model_invoked"])
        self.assertFalse(cli_report["brain_invoked"])

    def test_mock_model_registration_cannot_start_real_brain_research(self):
        registry = json.loads(
            registry_path(self.arguments, self.root).read_text(encoding="utf-8"))
        registry["entries"]["fixture_mock"] = {
            "kind": "mock", "provider": "mock", "responses": {},
        }
        override = self.root / "mock-registrations.json"
        override.write_text(json.dumps(registry), encoding="utf-8")
        args = [*self.arguments, "--registry", str(override)]
        selected = {"lead": "fixture_mock", "executor": "fixture_mock"}
        with self.assertRaisesRegex(ValueError, "mock model"):
            checked_selection(selected, args, self.root)
        with patch.object(entry, "Gateway") as gateway, redirect_stderr(StringIO()):
            code = entry.main([
                *args, "--lead", "fixture_mock",
                "--executor", "fixture_mock",
                "run-once", "--objective", "trial",
            ])
        self.assertEqual(code, 2)
        gateway.assert_not_called()
        output = StringIO()
        with redirect_stdout(output):
            rc = entry.main([
                *args, "--lead", "fixture_mock",
                "--executor", "fixture_mock",
                "preflight", "--region", "CHN",
            ])
        self.assertEqual(rc, 2)
        self.assertEqual(json.loads(output.getvalue())["models"], "BLOCKED")

    def test_registered_live_preflight_uses_fixed_default_budget(self):
        self.cfg.write_text("{}", encoding="utf-8")
        output = StringIO()
        with patch.dict(os.environ, {
            "ZAI_API_KEY": "offline", "MOONSHOT_API_KEY": "offline",
            "BRAIN_CREDENTIALS_FILE": "",
        }), patch.object(entry, "Gateway") as gateway, redirect_stdout(output):
            code = entry.main([
                *self.arguments, "--lead", "glm", "--executor", "kimi",
                "preflight", "--region", "CHN",
            ])
        self.assertEqual(code, 2)  # model is ready; BRAIN credentials are absent
        gateway.assert_not_called()
        report = json.loads(output.getvalue())
        self.assertEqual(report["model_budget"], "READY_LOCAL")
        self.assertEqual(report["models"], "READY_LOCAL")
        self.assertEqual(report["brain_credentials"], "BLOCKED")
        self.assertEqual(json.loads(self.cfg.read_text(encoding="utf-8"))["model_governance"],
                         DEFAULT_CONFIG["model_governance"])

    def test_local_preflight_completes_fixed_budget_from_system_defaults(self):
        self.cfg.write_text(json.dumps({"scope": {"region": "CHN"}}),
                            encoding="utf-8")
        credential = self.root / "credentials.json"
        credential.write_text(json.dumps({
            "email": "offline@example.invalid", "password": "offline-secret",
        }), encoding="utf-8")
        output = StringIO()
        with patch.dict(os.environ, {
            "ZAI_API_KEY": "offline", "MOONSHOT_API_KEY": "offline",
            "BRAIN_CREDENTIALS_FILE": str(credential),
        }), redirect_stdout(output):
            code = entry.main([
                *self.arguments, "--lead", "glm", "--executor", "kimi",
                "preflight",
            ])
        self.assertEqual(code, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["model_budget"], "READY_LOCAL")
        self.assertEqual(report["max_model_calls"], DEFAULT_CONFIG["model_governance"]["max_calls"])
        self.assertEqual(report["max_reported_tokens"],
                         DEFAULT_CONFIG["model_governance"]["max_reported_tokens"])
        self.assertEqual(report["models"], "READY_LOCAL")
        self.assertEqual(report["brain_credentials"], "READY_LOCAL")
        self.assertFalse(report["simulation_authorized"])
        persisted = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(persisted["model_governance"], DEFAULT_CONFIG["model_governance"])

    def test_preflight_initializes_missing_default_config_without_external_calls(self):
        self.cfg.unlink()
        output = StringIO()
        with patch.dict(os.environ, {
            "ZAI_API_KEY": "", "MOONSHOT_API_KEY": "",
            "BRAIN_CREDENTIALS_FILE": "",
        }), patch.object(entry, "Gateway") as gateway, redirect_stdout(output):
            code = entry.main([
                *self.arguments, "--config", str(self.cfg),
                "--lead", "glm", "--executor", "kimi",
                "preflight", "--region", "USA",
            ])
        self.assertEqual(code, 2)
        gateway.assert_not_called()
        report = json.loads(output.getvalue())
        self.assertEqual(report["config"], "READY_LOCAL")
        self.assertEqual(report["scope"], "READY_LOCAL")
        self.assertEqual(report["model_budget"], "READY_LOCAL")
        self.assertTrue(self.cfg.is_file())
        persisted = json.loads(self.cfg.read_text(encoding="utf-8"))
        expected_persisted = {key: value for key, value in DEFAULT_CONFIG.items()
                              if key != "model"}
        self.assertEqual(persisted, expected_persisted)

    def test_model_research_without_role_selection_still_fails_closed(self):
        with patch.object(entry, "Gateway") as gateway, redirect_stderr(StringIO()):
            code = entry.main([*self.arguments, "run-once", "--objective", "trial"])
        self.assertEqual(code, 2)
        gateway.assert_not_called()


if __name__ == "__main__":
    unittest.main()
