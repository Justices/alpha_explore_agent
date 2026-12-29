"""Current launch grammar and frozen campaign scope shared by CLI and Workbench."""

import io
import json
import unittest
from contextlib import redirect_stderr
from unittest.mock import Mock

from alpha_research.application.database_application import DatabaseApplication

from alpha_research.application.research_arguments import parse_research_arguments
from alpha_research.application.research_requests import ResearchRequestResolver, campaign_recovery
from alpha_research.cli_commands.parser import build_parser


class ResearchScopeTests(unittest.TestCase):
    def resolve(self, command, *args, **scope):
        parsed = parse_research_arguments([command, "--objective", "inspect margins", *args])
        return ResearchRequestResolver({"scope": scope}).resolve(parsed)

    def test_campaign_pins_dataset_order_budget_and_ppa_to_identity(self):
        args = [
            "--region",
            "USA",
            "--delay",
            "1",
            "--dataset",
            "one",
            "--dataset",
            "two",
            "--universe",
            "TOP",
            "--max-batches",
            "2",
            "--max-simulations",
            "10",
        ]
        plain = self.resolve("run-campaign", *args)
        scoped = self.resolve("run-campaign", *args, "--ppa")
        req = scoped.request
        self.assertEqual((req.dataset_ids, req.universe, req.delay), (("one", "two"), "TOP", 1))
        self.assertEqual((req.max_batches, req.max_simulations), (2, 10))
        self.assertTrue(req.ppa_profile)
        self.assertFalse(plain.request.ppa_profile)
        self.assertNotEqual(plain.research_id, scoped.research_id)
        self.assertEqual(self.resolve("run-campaign", *args).research_id, plain.research_id)

    def test_omitted_scope_stays_open_for_discovery(self):
        req = self.resolve("run-campaign", "--continuous", region="USA").request
        self.assertTrue(req.continuous)
        for field in ("dataset_ids", "category", "universe", "max_batches", "max_simulations"):
            self.assertIsNone(getattr(req, field), field)

    def test_missing_region_bad_limits_and_conflicting_defaults_are_refused(self):
        for cmd, fields, scope in (
            ("run-campaign", [], {}),
            ("run-super", [], {}),
            ("run-campaign", ["--delay", "0"], {"region": "USA"}),
            ("run-campaign", ["--max-batches", "0"], {"region": "USA"}),
            ("run-campaign", ["--dataset", "one"], {"region": "USA", "dataset_id": "two"}),
            ("run-campaign", ["--universe", "TOP"], {"region": "USA", "universe": "OTHER"}),
            ("run-super", ["--region", "USA"], {"region": "EUR"}),
            ("run-super", ["--max-iterations", "21"], {"region": "USA"}),
            ("run-optimization", ["--alpha-id", "A", "--region", "USA"], {"region": "EUR"}),
        ):
            with self.subTest(command=cmd, args=fields), self.assertRaises(ValueError):
                self.resolve(cmd, *fields, **scope)

    def test_native_requests_preserve_family_and_source(self):
        native = self.resolve("run-super", "--region", "USA", "--max-iterations", "20").request
        self.assertEqual((native.workflow, native.region, native.max_iterations), ("super", "USA", 20))
        opt = self.resolve("run-optimization", "--alpha-id", "source").request
        self.assertEqual((opt.workflow, opt.source_alpha_id), ("optimization", "source"))
        self.assertIsNone(opt.region)

    def test_native_plans_query_the_scope_used_for_execution(self):
        for family, flags, configured, expected in (
            ("super", [], {"region": "USA", "delay": 1}, ("USA", 1)),
            ("super", ["--region", "USA", "--delay", "0"], {"region": "USA", "delay": 0}, ("USA", 0)),
            ("optimization", ["--alpha-id", "A"], {"region": "USA"}, ("A", "USA")),
            ("optimization", ["--alpha-id", "A", "--region", "USA"], {"region": "USA"}, ("A", "USA")),
            ("optimization", ["--alpha-id", "A"], {}, ("A", None)),
        ):
            with self.subTest(family=family, flags=flags):
                configuration, catalog = Mock(), Mock()
                configuration.snapshot.return_value = {"config": {"scope": configured}}
                app = DatabaseApplication(None, configuration, catalog, None)
                args = parse_research_arguments(["plan-" + family, "--objective", "inspect", *flags])
                app.plan(args)
                run = self.resolve("run-" + family, *flags, **configured).request
                if family == "super":
                    catalog.super_scope.assert_called_once_with(*expected)
                    self.assertEqual((run.region, run.delay), expected)
                else:
                    catalog.source.assert_called_once_with(*expected)
                    self.assertEqual((run.source_alpha_id, run.region), expected)

    def test_invalid_native_plan_stops_before_catalog_access(self):
        for family, flags, configured in (
            ("super", [], {}),
            ("super", ["--region", "EUR"], {"region": "USA"}),
            ("super", ["--delay", "0"], {"region": "USA", "delay": 1}),
            ("optimization", ["--alpha-id", "A", "--region", "EUR"], {"region": "USA"}),
        ):
            with self.subTest(family=family, flags=flags):
                configuration, catalog = Mock(), Mock()
                configuration.snapshot.return_value = {"config": {"scope": configured}}
                app = DatabaseApplication(None, configuration, catalog, None)
                args = parse_research_arguments(["plan-" + family, "--objective", "inspect", *flags])
                with self.assertRaises(ValueError):
                    app.plan(args)
                with self.assertRaises(ValueError):
                    self.resolve("run-" + family, *flags, **configured)
                self.assertEqual(catalog.mock_calls, [])

    def test_recovery_targets_original_task_and_cannot_enter_new_admission(self):
        from contextlib import nullcontext
        from unittest.mock import patch
        from alpha_research.application.cli import run_application

        parser = build_parser()
        for alias in ("recover", "recover-task", "recover-research", "recover-workflow"):
            for option, kind in (("--batch-id", "batch"), ("--intent-id", "intent"),
                                 ("--prestudy-batch-id", "prestudy")):
                target = "target" if kind == "intent" else {"batch_id": "target", "steps": ["tag"]}
                scope = [] if kind == "intent" else ["--recovery-target", json.dumps(target)]
                args = parser.parse_args([alias, "original", option, "target", *scope,
                                          "--action-id", "a"*32, "--expected-launch-id", "b"*32,
                                          "--expected-revision", "c"*64])
                app = Mock()
                app.supervisor.resume.return_value = dict(task_id="original", launch_id="launch")
                with self.subTest(alias=alias, option=option), patch(
                    "alpha_research.application.cli.database_application", return_value=nullcontext(app)
                ):
                    with self.assertRaisesRegex(ValueError, "original database task"):
                        ResearchRequestResolver({}).resolve(args)
                    run_application(args, [])
                    app.supervisor.resume.assert_called_once_with(task_id="original", command=kind, target=target,
                                                                  workflow=None, action_id="a"*32,
                                                                  launch_id="b"*32, revision="c"*64)
                    app.start.assert_not_called()
                    app.supervisor.wait.assert_called_once_with("original", launch_id="launch", external_timeout=None)

    def test_recovery_cannot_rebind_scope_budget_or_authority(self):
        command = ["run-campaign", "--resume-campaign", "original"]
        parse = parse_research_arguments
        self.assertEqual(campaign_recovery(parse(command))["task_id"], "original")
        self.assertEqual(
            campaign_recovery(parse(command + ["--attribution-only"]))["command"], "attribution"
        )
        for flags in (
            ["--continuous", "--attribution-only"],
            ["--region", "USA"],
            ["--ppa"],
            ["--dataset", "other"],
            ["--simulation-slots", "2"],
            ["--max-simulations", "10"],
            ["--max-batches", "2"],
            ["--operation-id", "new"],
        ):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                campaign_recovery(parse(command + flags))

    def test_prestudy_requires_authorization_and_honors_explicit_budget(self):
        parser = build_parser()
        command = [
            "prestudy-fields",
            "--region",
            "USA",
            "--dataset",
            "analyst10",
            "--delay",
            "1",
            "--universe",
            "TOP3000",
            "--field-count",
            "20",
        ]
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(command)
        for flags, expected in (([], 240), (["--max-simulations", "24"], 24)):
            with self.subTest(budget=expected):
                args = parser.parse_args(command + ["--allow-brain-simulation", *flags])
                resolved = ResearchRequestResolver({}).resolve(args)
                self.assertEqual(args.simulation_slots, 1)
                self.assertFalse(resolved.needs_model)
                self.assertEqual(resolved.request.dataset_ids, ("analyst10",))
                self.assertEqual(resolved.request.max_simulations, expected)
                args.allow_brain_simulation = False
                with self.assertRaises(ValueError):
                    ResearchRequestResolver({}).resolve(args)
