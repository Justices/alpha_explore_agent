"""Offline CLI-agent diagnostic and environment contracts."""
import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from alpha_research.integrations.model.providers.cli import CliModelProvider, LocalCliModelTool, _cli_failure_kind
from alpha_research.agents.model_contracts import ProviderRequest
from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.providers.executable import CliModelError
from alpha_research.integrations.model.providers.cli_environment import resolve_cli_environment


class CliProviderDiagnosticTests(unittest.TestCase):
    def test_codex_terminal_error_takes_precedence_over_earlier_output(self):
        earlier = json.dumps({"type": "item.completed", "item": {
            "type": "agent_message", "text": "rate_limit_error private-fixture"}})
        for message, expected in (
            ("stream disconnected before completion: private-fixture", "STREAM_INTERRUPTED"),
            ("unexpected status 429 Too Many Requests", "PROVIDER_LIMIT_OR_OVERLOAD"),
            ("You've hit your usage limit", "PROVIDER_LIMIT_OR_OVERLOAD"),
            ("unexpected status 503 Service Unavailable", "PROVIDER_SERVICE_ERROR"),
            ("unexpected status 401 Unauthorized", "AUTHENTICATION_REQUIRED_OR_FAILED"),
            ("error sending request for url (private-fixture)", "NETWORK_OR_TLS_FAILURE"),
            ("private-fixture", "CLI_EXIT_UNCLASSIFIED"),
        ):
            with self.subTest(message=message):
                last = json.dumps({"type": "turn.failed", "error": {"message": message}})
                self.assertEqual(_cli_failure_kind("", earlier + "\n" + last), expected)
        self.assertEqual(_cli_failure_kind("", '{"type":"error","message":"usage_limit_reached"}'),
                         "PROVIDER_LIMIT_OR_OVERLOAD")
        self.assertEqual(_cli_failure_kind("", earlier), "CLI_EXIT_UNCLASSIFIED")
        self.assertEqual(_cli_failure_kind("earlier rate limit exceeded",
                         '{"type":"turn.failed","error":{"message":"unexpected status 503"}}'),
                         "PROVIDER_SERVICE_ERROR")
        self.assertEqual(_cli_failure_kind("", '{"error":{"code":"invalid_api_key"}}'),
                         "AUTHENTICATION_REQUIRED_OR_FAILED")
        self.assertEqual(_cli_failure_kind("", '{"type":"error","error":[]}' + "\n{broken"),
                         "CLI_EXIT_UNCLASSIFIED")

    def test_local_cli_timeout_and_untrusted_error_metadata(self):
        tool = LocalCliModelTool({"provider": "codex_cli"}, {})
        provider = CliModelProvider(tool.config, tool=tool)
        with (patch("alpha_research.integrations.model.providers.cli.resolve_cli_executable",
                    return_value="offline"),
              patch("subprocess.run", side_effect=subprocess.TimeoutExpired("private", 240)),
              self.assertRaises(ModelError) as timeout):
            provider.complete(ProviderRequest.create("analyze_field_semantics", {}))
        self.assertIn("TIMEOUT", timeout.exception.safe_detail())
        self.assertNotIn("private", timeout.exception.safe_detail())
        unsafe = ModelError("private", reason="private", exit_code=True, call_id="private")
        self.assertEqual(unsafe.safe_detail(), "")

    def test_classification_uses_fixed_codes_only(self):
        for output, expected in (
            ("Claude Code requires git-bash", "GIT_BASH_UNAVAILABLE"),
            ("Not logged in; please run /login", "AUTHENTICATION_REQUIRED_OR_FAILED"),
            ("error: unknown option '--fixture'", "CLI_ARGUMENT_UNSUPPORTED"),
            ("rate_limit_error", "PROVIDER_LIMIT_OR_OVERLOAD"),
            ("self signed certificate", "NETWORK_OR_TLS_FAILURE"),
            ("secret=private-fixture", "CLI_EXIT_UNCLASSIFIED"),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(_cli_failure_kind(output, ""), expected)
        self.assertEqual(_cli_failure_kind(b"", b"\xff\nNot logged in"), "AUTHENTICATION_REQUIRED_OR_FAILED")

    def test_claude_environment_keeps_only_provider_owned_credentials(self):
        tool = LocalCliModelTool({"provider": "claude_cli"}, {
            "PATH": "fixture",
            "CLAUDE_CODE_GIT_BASH_PATH": r"C:\Git\bin\bash.exe",
            "BRAIN_PASSWORD": "must-not-pass",
            "ANTHROPIC_API_KEY": "claude-fixture",
            "ANTHROPIC_BASE_URL": "https://example.invalid",
            "ANTHROPIC_MODEL": "fixture-model",
            "ANTHROPIC_AUTH_TOKEN": "claude-token-fixture",
            "DEEPSEEK_API_KEY": "must-not-pass",
            "ANTHROPIC_UNREVIEWED_VARIABLE": "must-not-pass",
        })
        result = subprocess.CompletedProcess([], 0, json.dumps({
            "type": "result", "subtype": "success", "result": '{"ok":true}'
        }), "")
        with patch("alpha_research.integrations.model.providers.cli.resolve_cli_executable",
                   return_value="claude"), patch("subprocess.run", return_value=result) as run:
            message, _, _, _ = tool.invoke("fixture")
        self.assertEqual(json.loads(message), {"ok": True})
        env = run.call_args.kwargs["env"]
        self.assertEqual(env["CLAUDE_CODE_GIT_BASH_PATH"], r"C:\Git\bin\bash.exe")
        self.assertNotIn("BRAIN_PASSWORD", env)
        self.assertEqual(env["ANTHROPIC_API_KEY"], "claude-fixture")
        self.assertEqual(env["ANTHROPIC_AUTH_TOKEN"], "claude-token-fixture")
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "https://example.invalid")
        self.assertEqual(env["ANTHROPIC_MODEL"], "fixture-model")
        self.assertNotIn("DEEPSEEK_API_KEY", env)
        self.assertNotIn("ANTHROPIC_UNREVIEWED_VARIABLE", env)
        codex_env = resolve_cli_environment("codex_cli", tool.environ)
        self.assertNotIn("ANTHROPIC_API_KEY", codex_env)
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", codex_env)
        self.assertNotIn("ANTHROPIC_BASE_URL", codex_env)
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.PIPE)
        self.assertEqual(run.call_args.kwargs["input"], "fixture")
        self.assertEqual(run.call_args.args[0][-2:], ["--tools", ""])

    def test_cc_switch_settings_reloaded_and_isolated_per_call(self):
        with TemporaryDirectory() as directory:
            settings = Path(directory) / ".claude" / "settings.json"
            settings.parent.mkdir()
            parent = {"HOME": directory, "USERPROFILE": directory,
                      "PATH": "fixture", "ANTHROPIC_BASE_URL": "https://stale.invalid",
                      "ANTHROPIC_API_KEY": "stale-key", "BRAIN_PASSWORD": "private"}
            tool = LocalCliModelTool({"provider": "claude_cli"}, parent)
            result = subprocess.CompletedProcess([], 0, json.dumps({
                "type": "result", "subtype": "success", "result": '{"ok":true}'
            }), "")
            with patch("alpha_research.integrations.model.providers.cli.resolve_cli_executable",
                       return_value="claude"), patch("subprocess.run", return_value=result) as run:
                for index in (1, 2):
                    settings.write_text(json.dumps({
                        "env": {"ANTHROPIC_BASE_URL": f"https://route-{index}.invalid",
                                "ANTHROPIC_AUTH_TOKEN": f"token-{index}",
                                "BRAIN_PASSWORD": "private", "NODE_OPTIONS": "untrusted"},
                        "model": f"model-{index}",
                        "apiKeyHelper": "must-not-execute", "hooks": {"fixture": "must-not-execute"},
                    }), encoding="utf-8")
                    tool.invoke("fixture")
                    env = run.call_args.kwargs["env"]
                    self.assertEqual(env["ANTHROPIC_BASE_URL"], f"https://route-{index}.invalid")
                    self.assertEqual(env["ANTHROPIC_AUTH_TOKEN"], f"token-{index}")
                    self.assertEqual(env["ANTHROPIC_MODEL"], f"model-{index}")
                    self.assertNotIn("ANTHROPIC_API_KEY", env)
                    self.assertNotIn("BRAIN_PASSWORD", env)
                    self.assertNotIn("NODE_OPTIONS", env)
                    args = run.call_args.args[0]
                    self.assertEqual(args[args.index("--setting-sources") + 1], "")
                    self.assertEqual(args[args.index("--tools") + 1], "")
                    self.assertNotIn("must-not-execute", str(args))
                settings.write_text('{"env":{"ANTHROPIC_BASE_URL":"https://missing.invalid"}}',
                                    encoding="utf-8")
                with self.assertRaisesRegex(CliModelError, "requires ANTHROPIC_API_KEY"):
                    tool.invoke("fixture")
                self.assertEqual(run.call_count, 2)
                settings.write_text("{malformed-secret-fixture", encoding="utf-8")
                with self.assertRaisesRegex(CliModelError, "^CLAUDE_USER_SETTINGS_UNREADABLE$"):
                    tool.invoke("fixture")
                self.assertEqual(run.call_count, 2)
                self.assertNotIn("ANTHROPIC_AUTH_TOKEN",
                                 resolve_cli_environment("codex_cli", parent))

    def test_custom_endpoint_missing_auth_is_blocked_before_execution(self):
        tool = LocalCliModelTool({"provider": "claude_cli"}, {
            "PATH": "fixture", "ANTHROPIC_BASE_URL": "https://example.invalid"
        })
        with patch("subprocess.run") as run:
            with self.assertRaisesRegex(CliModelError, "requires ANTHROPIC_API_KEY"):
                tool.invoke("fixture")
        run.assert_not_called()

    def test_invalid_decision_logs_safe_stage_and_keeps_usage(self):
        for message, reason in (
            ("  ", "EMPTY_RESPONSE"),
            ('{"fields": []}\n\n<system-reminder>\nOutput token limit hit. Resume directly.\n</system-reminder>',
             "OUTPUT_TOKEN_LIMIT"),
            ('{"private-fixture":', "INVALID_JSON_SYNTAX"),
            ("[]", "DECISION_NOT_OBJECT"),
            ('{"private-fixture": NaN}', "DECISION_SERIALIZATION"),
        ):
            with self.subTest(reason=reason):
                tool = Mock()
                tool.invoke.return_value = (message, {"input_tokens": 10, "output_tokens": 3}, None, None)
                provider = CliModelProvider({"provider": "claude_cli"}, tool=tool)
                with self.assertLogs("alpha_runtime.alpha_research.integrations.model.providers.cli",
                                     level="ERROR") as captured:
                    with self.assertRaisesRegex(ModelError, "invalid JSON decision") as failure:
                        provider.complete(ProviderRequest.create("construct_field_expressions", {}))
                self.assertIn("reason=" + reason, captured.output[0])
                self.assertNotIn("private-fixture", captured.output[0])
                self.assertEqual(failure.exception.receipt.response_text, message)
                self.assertEqual(failure.exception.receipt.usage,
                                 {"input_tokens": 10, "output_tokens": 3})
                tool.invoke.assert_called_once()

    def test_failure_does_not_expose_raw_output(self):
        tool = LocalCliModelTool({"provider": "claude_cli"}, {"PATH": "fixture"})
        result = subprocess.CompletedProcess([], 1, "", "Not logged in. secret=private-fixture")
        with patch("alpha_research.integrations.model.providers.cli.resolve_cli_executable",
                   return_value="claude"), patch("subprocess.run", return_value=result):
            with self.assertRaisesRegex(CliModelError, "AUTHENTICATION_REQUIRED_OR_FAILED") as raised:
                tool.invoke("fixture")
        self.assertNotIn("private-fixture", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
