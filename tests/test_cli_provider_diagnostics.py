"""Offline CLI-agent diagnostic and environment contracts."""
import json
import subprocess
import unittest
from unittest.mock import patch

from alpha_research.integrations.model.providers.cli import LocalCliModelTool, _cli_failure_kind
from alpha_research.integrations.model.providers.executable import CliModelError


class CliProviderDiagnosticTests(unittest.TestCase):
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

    def test_claude_environment_keeps_git_bash_path_not_credentials(self):
        tool = LocalCliModelTool({"provider": "claude_cli"}, {
            "PATH": "fixture",
            "CLAUDE_CODE_GIT_BASH_PATH": r"C:\Git\bin\bash.exe",
            "BRAIN_PASSWORD": "must-not-pass",
            "ANTHROPIC_API_KEY": "must-not-pass",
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
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.PIPE)
        self.assertEqual(run.call_args.kwargs["input"], "fixture")
        self.assertEqual(run.call_args.args[0][-2:], ["--tools", ""])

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
