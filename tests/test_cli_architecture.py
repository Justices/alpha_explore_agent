"""Split CLI adapters must preserve command grammar and fail-closed defaults."""

import io
import os
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from alpha_research.cli import main
from alpha_research.cli_commands.parser import build_parser


class CliBoundaryTests(unittest.TestCase):
    def test_grammar_declares_database_entrypoints(self):
        parser = build_parser()
        for argv in (
            ["status"],
            ["db-task", "--waiting"],
            ["db-catalog", "settings"],
            ["resume", "--task-id", "t"],
        ):
            with self.subTest(argv=argv):
                self.assertEqual(parser.parse_args(argv).command, argv[0])

    def test_launch_grammar_excludes_local_state(self):
        for command in (
            ["run-campaign", "--region", "USA", "--objective", "test", "--dataset", "demo"],
            ["plan-regular", "--region", "USA", "--delay", "1"],
            ["run-super", "--objective", "test", "--region", "EUR"],
            ["plan-super", "--objective", "test", "--region", "EUR"],
            ["plan-optimization", "--alpha-id", "AA"],
            ["run-optimization", "--alpha-id", "AA", "--objective", "test"],
        ):
            with self.subTest(command=command):
                args = build_parser().parse_args(command)
                self.assertEqual(args.command, command[0])
                self.assertNotIn("state_root", vars(args))
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            build_parser().parse_args(["run-super", "--region", "USA", "--objective", "test", "--state-root", "path"])

    def test_status_adapter_requires_no_credentials_or_external_calls(self):
        with tempfile.TemporaryDirectory() as location:
            output, error = io.StringIO(), io.StringIO()
            with (
                patch.dict(os.environ, {}, clear=True),
                patch("alpha_research.application.cli.database_application", side_effect=AssertionError),
                redirect_stdout(output),
                redirect_stderr(error),
            ):
                code = main(["status"])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(error.getvalue()), {"error": "DATABASE_NOT_CONFIGURED"})
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(list(Path(location).iterdir()), [])

    def test_refresh_requires_explicit_permission(self):
        with (
            patch(
                "alpha_research.cli_commands.database_catalog.refresh_platform_catalog",
                side_effect=AssertionError("no BRAIN before explicit opt-in"),
            ),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(main(["db-catalog-refresh", "settings"]), 2)
            self.assertEqual(json.loads(err.getvalue())["error"], "CATALOG_COMMAND_DENIED")
            self.assertEqual(out.getvalue(), "")

    def test_domain_packages_do_not_depend_on_cli_adapters(self):
        package_root = Path(__file__).resolve().parents[1] / "alpha_research"
        domain_packages = (
            "agents",
            "expressions",
            "integrations",
            "orchestration",
            "qualification",
            "research_cycle",
            "simulation",
            "state",
            "workflows",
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
            "cli.py",
            "task_composition.py",
            "database_application.py",
            "task_supervisor.py",
            "research_worker.py",
            "database_profiles.py",
        ):
            self.assertTrue((application_root / module).is_file(), module)
        self.assertNotIn("TaskRepository", cli_source)
        self.assertNotIn("SingleWriterLock", cli_source)
        for module in application_root.rglob("*.py"):
            source = module.read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.cli_commands", source, str(module))
        from alpha_research.state.postgresql.tasks import TaskQueries

        for query in ("capacity", "report", "inspect", "model_totals", "waiting", "batches"):
            self.assertTrue(callable(getattr(TaskQueries, query)), query)
        with (
            patch("alpha_research.application.cli.open_database_tasks") as queries,
            patch("alpha_research.application.cli.open_database_supervisor", side_effect=AssertionError),
            patch("alpha_research.application.cli.database_application", side_effect=AssertionError),
            redirect_stdout(io.StringIO()) as out,
        ):
            queries.return_value.__enter__.return_value.capacity.return_value = {"waiting": 5}
            self.assertEqual(main(["status"]), 0)
            self.assertEqual(json.loads(out.getvalue()), {"storage": "postgresql", "waiting": 5})

    def test_file_launch_environment_cannot_reassert_authority(self):
        with (
            patch.dict(os.environ, {"ALPHA_RESEARCH_TASK_LAUNCH_ID": "old"}),
            patch("alpha_research.application.cli.database_application", side_effect=AssertionError),
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(main(["resume", "--task-id", "t"]), 2)
            self.assertEqual(json.loads(err.getvalue()), {"error": "DATABASE_LEASE_REQUIRED"})

    def test_research_discovery_requires_permission_and_operation_identity(self):
        argv = [
            "cognition-research",
            "--region",
            "USA",
            "--delay",
            "1",
            "--universe",
            "TOP",
            "--dataset",
            "demo",
        ]
        for incomplete in (["--operation-id", "a" * 32], ["--allow-model-call"]):
            with (
                self.subTest(flags=incomplete),
                self.assertRaises(SystemExit),
                redirect_stderr(io.StringIO()),
            ):
                build_parser().parse_args(argv + incomplete)
        parsed = build_parser().parse_args(argv + ["--operation-id", "a" * 32, "--allow-model-call"])
        self.assertEqual(parsed.dataset_id, "demo")
        self.assertFalse(parsed.include_signal_patterns)

    def test_control_dispatch_is_split_by_command_responsibility(self):
        package_root = Path(__file__).resolve().parents[1] / "alpha_research"
        cli_root = package_root / "cli_commands"
        for module in ("database_catalog.py", "database_tasks.py", "models.py"):
            self.assertTrue((cli_root / module).is_file(), module)
        with (
            patch("alpha_research.application.cli.open_database_supervisor") as supervisor,
            patch("alpha_research.application.cli.database_application", side_effect=AssertionError),
            redirect_stdout(io.StringIO()),
        ):
            pause = supervisor.return_value.__enter__.return_value.control_queue
            pause.return_value = {}
            self.assertEqual(main(["stop", "--operation-id", "f"*32]), 0)
            pause.assert_called_once_with("pause", "f"*32)

    def test_history_sync_requires_a_bound_login_and_reports_incomplete_scans(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("alpha_research.application.history.DatabaseAccount") as account,
            patch("alpha_research.application.history.ResearchDatabases.for_brain") as bind,
            patch("alpha_research.application.history.synchronize_account_history") as sync,
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()) as error,
        ):
            self.assertEqual(main(["sync-backtest-cache"]), 2)
            self.assertEqual(json.loads(error.getvalue()), {"error": "DATABASE_NOT_CONFIGURED"})
            account.assert_not_called()
            os.environ.update(ALPHA_RESEARCH_DB_SOURCE="LIVE",
                              ALPHA_RESEARCH_DB_ORIGIN="https://api.worldquantbrain.com")
            sync.return_value = {"status": "PARTIAL", "indexed": 1}
            self.assertEqual(main(["sync-backtest-cache"]), 2)
            self.assertEqual(json.loads(output.getvalue()), sync.return_value)
            bind.assert_called_once_with(account.return_value)
            sync.assert_called_once_with(account.return_value, bind.return_value)
            account.return_value.close.assert_called_once_with()
            bind.return_value.close.assert_called_once_with()

    def test_old_workspace_commands_are_unavailable(self):
        for command in (
            "orchestration-status",
            "brain-readonly-check",
            "db-catalog-project",
        ):
            with (
                self.subTest(command=command),
                self.assertRaises(SystemExit),
                redirect_stderr(io.StringIO()) as err,
            ):
                main([command])
            self.assertIn("invalid choice", err.getvalue())


if __name__ == "__main__":
    unittest.main()
