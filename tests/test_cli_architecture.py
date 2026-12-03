"""Split CLI adapters must preserve command grammar and fail-closed defaults."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from alpha_research.cli import main
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.cli_commands.parser import build_parser
from alpha_research.cli_commands.orchestration import ORCHESTRATION_COMMANDS


class CliBoundaryTests(unittest.TestCase):
    def test_grammar_declares_offline_and_production_entrypoints(self):
        parser = build_parser()
        with tempfile.TemporaryDirectory() as root:
            for argv, command in (
                (["--state-root", root, "status"], "status"),
                (["--state-root", root, "orchestration-status", "0" * 32],
                 "orchestration-status"),
                (["--state-root", root, "brain-readonly-check", "--region",
                  "USA", "--delay", "1", "--universe", "TOP3000"],
                 "brain-readonly-check"),
            ):
                with self.subTest(command=command):
                    parsed = parser.parse_args(argv)
                    self.assertEqual(parsed.command, command)
            self.assertIn("orchestration-release-gate", ORCHESTRATION_COMMANDS)
            self.assertNotIn("brain-readonly-check", ORCHESTRATION_COMMANDS)
            self.assertNotIn("run-super", ORCHESTRATION_COMMANDS)

    def test_status_adapter_requires_no_credentials_or_external_calls(self):
        with tempfile.TemporaryDirectory() as location:
            output, error = io.StringIO(), io.StringIO()
            with (patch("alpha_research.cli.Gateway",
                        side_effect=AssertionError("BRAIN access denied")),
                  patch("alpha_research.cli.build_model_runtime",
                        side_effect=AssertionError("paid model denied")),
                  redirect_stdout(output), redirect_stderr(error)):
                code = main(["--state-root", location, "status"])
            self.assertEqual(code, 0, error.getvalue())
            data = json.loads(output.getvalue())
            self.assertIn("global_alpha_pool", data)
            self.assertIn("unfinished_batches", data)
            self.assertIn("campaigns", data)

    def test_probe_and_knowledge_commands_are_not_implicit_live(self):
        from alpha_research.cli_commands.diagnostics import PROBE_COMMANDS
        from alpha_research.cli_commands.knowledge import KNOWLEDGE_COMMANDS
        self.assertIn("brain-readonly-check", PROBE_COMMANDS)
        self.assertNotIn("tag-alpha", PROBE_COMMANDS)
        self.assertNotIn("orchestration-run", KNOWLEDGE_COMMANDS)
        with tempfile.TemporaryDirectory() as location:
            out, err = io.StringIO(), io.StringIO()
            with (patch("alpha_research.cli.Gateway",
                        side_effect=AssertionError("no BRAIN before explicit opt-in")),
                  redirect_stdout(out), redirect_stderr(err)):
                result = main(["--state-root", location,
                               "brain-readonly-check", "--region", "USA",
                               "--delay", "1", "--universe", "TOP3000"])
            self.assertEqual(result, 2)
            self.assertIn("--allow-brain-read", err.getvalue())
            self.assertEqual(out.getvalue(), "")

    def test_cli_and_canary_modules_follow_domain_boundaries(self):
        package_root = Path(__file__).resolve().parents[1] / "alpha_research"
        self.assertEqual(list(package_root.glob("cli_*.py")), [])
        self.assertTrue((package_root / "cli_commands" / "parser.py").is_file())
        parser_sections = package_root / "cli_commands" / "parser_sections"
        for section in (
                "diagnostics", "models", "orchestration", "research",
                "knowledge", "canary", "maintenance"):
            self.assertTrue((parser_sections / (section + ".py")).is_file())
        canary_root = package_root / "workflows" / "regular" / "canary"
        self.assertTrue((canary_root / "service.py").is_file())
        for module in canary_root.glob("*.py"):
            source = module.read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.cli_commands", source, module.name)
            self.assertNotIn("alpha_research.cli_", source, module.name)

    def test_domain_packages_do_not_depend_on_cli_adapters(self):
        package_root = Path(__file__).resolve().parents[1] / "alpha_research"
        domain_packages = (
            "agents", "expressions", "integrations", "orchestration",
            "qualification", "research_cycle", "simulation", "state", "workflows",
        )
        for package in domain_packages:
            for module in (package_root / package).rglob("*.py"):
                source = module.read_text(encoding="utf-8")
                self.assertNotIn("alpha_research.cli_commands", source, str(module))
                self.assertNotIn("alpha_research.cli_", source, str(module))

    def test_cli_and_status_are_thin_adapters(self):
        package_root = Path(__file__).resolve().parents[1] / "alpha_research"
        cli_source = (package_root / "cli.py").read_text(encoding="utf-8")
        self.assertLessEqual(len(cli_source.splitlines()), 40)
        application_root = package_root / "application"
        for module in (
                "cli.py", "cli_guards.py", "cli_registry.py",
                "research_application.py", "composition.py", "execution_resources.py",
                "research_execution.py", "dependencies.py"):
            self.assertTrue((application_root / module).is_file(), module)
        self.assertLessEqual(
            len((application_root / "research_application.py").read_text(
                encoding="utf-8").splitlines()), 60)
        for module in application_root.rglob("*.py"):
            source = module.read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.cli_commands", source, str(module))
        status_adapter = package_root / "cli_commands" / "status.py"
        self.assertLessEqual(len(status_adapter.read_text(encoding="utf-8").splitlines()), 30)
        query_root = package_root / "application" / "queries" / "research"
        for module in ("campaigns.py", "records.py", "record_details.py", "service.py"):
            self.assertTrue((query_root / module).is_file(), module)
        self.assertLessEqual(
            len((query_root / "records.py").read_text(
                encoding="utf-8").splitlines()), 180)

    def test_entry_guards_use_the_declared_live_command_set(self):
        from types import SimpleNamespace
        from alpha_research.application.cli_guards import validate_entry_guards

        with tempfile.TemporaryDirectory() as location:
            args = SimpleNamespace(command="run")
            marker = SimpleNamespace(exists=lambda: True, is_symlink=lambda: False)
            with patch("alpha_research.application.cli_guards.marker_path",
                       return_value=marker), redirect_stderr(io.StringIO()):
                self.assertEqual(validate_entry_guards(args, Path(location), None), 2)

    def test_entry_guards_allow_non_live_command_in_mock_workspace(self):
        from types import SimpleNamespace
        from alpha_research.application.cli_guards import validate_entry_guards

        with tempfile.TemporaryDirectory() as location:
            args = SimpleNamespace(command="status")
            marker = SimpleNamespace(exists=lambda: True, is_symlink=lambda: False)
            with patch("alpha_research.application.cli_guards.marker_path",
                       return_value=marker), redirect_stderr(io.StringIO()):
                self.assertIsNone(validate_entry_guards(args, Path(location), None))

    def test_control_dispatch_is_split_by_command_responsibility(self):
        package_root = Path(__file__).resolve().parents[1] / "alpha_research"
        cli_root = package_root / "cli_commands"
        self.assertLessEqual(
            len((cli_root / "control_dispatch.py").read_text(
                encoding="utf-8").splitlines()), 30)
        for module in ("control_orchestration.py", "control_state.py",
                       "control_auxiliary.py"):
            self.assertTrue((cli_root / module).is_file(), module)

    def test_orchestration_requires_roles_not_live_transport(self):
        with tempfile.TemporaryDirectory() as location:
            config_path = Path(location) / "config" / "nastu_quant.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps(DEFAULT_CONFIG), encoding="utf-8")
            output, error = io.StringIO(), io.StringIO()
            with (patch("alpha_research.cli.Gateway",
                        side_effect=AssertionError("BRAIN access denied")),
                  patch("alpha_research.cli.build_model_runtime",
                        side_effect=AssertionError("paid model denied")),
                  redirect_stdout(output), redirect_stderr(error)):
                code = main(["--state-root", location,
                             "orchestration-release-gate", "f" * 32])
            self.assertEqual(code, 2)
            self.assertIn("orchestration preparation failed: ResearchControlError", error.getvalue())
            self.assertEqual(output.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
