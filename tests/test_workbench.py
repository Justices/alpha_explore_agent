"""Browser request translation, planning permission and manual record validation."""

import unittest
from contextlib import nullcontext
from unittest.mock import Mock

from workbench.api.requests import plan_arguments, research_arguments
from workbench.application.commands import WorkbenchCommands
from workbench.persistence.records import validate_workbench_records


class WorkbenchArgumentTests(unittest.TestCase):
    def test_explicit_empty_dataset_never_falls_back_to_all_datasets(self):
        workspace = Mock()
        commands = WorkbenchCommands(workspace)
        for path, scope in (("/api/plan", {"region": "USA"}), ("/api/launch", {"region": "USA", "objective": "x"})):
            for value in ([], None, [""], ["a", " a "]):
                with self.subTest(path=path, value=value), self.assertRaises(ValueError):
                    commands.execute(path, dict(scope, dataset_ids=value), None)
        workspace.open.assert_not_called()
        app = workspace.open.return_value
        app.start.return_value = {"replayed": False}
        commands.execute("/api/launch", dict(region="USA", objective="x"), None)
        self.assertIsNone(app.start.call_args.args[0].dataset)

    def test_regular_arguments_preserve_user_scope_and_ppa_profile(self):
        workflow, args, primary = research_arguments(
            {
                "workflow": "regular",
                "region": "USA",
                "objective": "quality",
                "dataset_ids": ["analyst10", "fundamental6"],
                "category": "Financial",
                "delay": 1,
                "universe": "TOP3000",
                "max_batches": 2,
                "ppa": True,
            }
        )
        self.assertEqual(workflow, "regular")
        self.assertIsNone(primary)
        self.assertEqual(
            args,
            [
                "run-campaign",
                "--region=USA",
                "--objective=quality",
                "--max-batches=2",
                "--category=Financial",
                "--delay=1",
                "--universe=TOP3000",
                "--dataset=analyst10",
                "--dataset=fundamental6",
                "--ppa",
            ],
        )

    def test_super_arguments_are_bounded_and_keep_native_scope(self):
        workflow, args, primary = research_arguments(
            {
                "workflow": "super",
                "region": "USA",
                "objective": "selection research",
                "delay": 1,
                "max_iterations": 4,
            }
        )
        self.assertEqual(workflow, "super")
        self.assertIsNone(primary)
        self.assertEqual(
            args,
            [
                "run-super",
                "--region=USA",
                "--objective=selection research",
                "--max-iterations=4",
                "--delay=1",
            ],
        )

    def test_optimization_requires_source_alpha_and_returns_it_as_primary_id(self):
        workflow, args, primary = research_arguments(
            {
                "workflow": "optimization",
                "alpha_id": "YPaepL9o",
                "objective": "reduce turnover",
                "region": "USA",
                "max_iterations": 3,
            }
        )
        self.assertEqual(workflow, "optimization")
        self.assertEqual(primary, "YPaepL9o")
        self.assertEqual(
            args,
            [
                "run-optimization",
                "--alpha-id=YPaepL9o",
                "--objective=reduce turnover",
                "--max-iterations=3",
                "--region=USA",
            ],
        )

    def test_invalid_workflow_budgets_and_unknown_fields_are_rejected(self):
        invalid = [
            {
                "workflow": "super",
                "region": "USA",
                "objective": "x",
                "max_iterations": 0,
            },
            {
                "workflow": "optimization",
                "alpha_id": "A",
                "objective": "x",
                "max_iterations": 21,
            },
            {
                "workflow": "optimization",
                "alpha_id": "A",
                "objective": "x",
                "surprise": True,
            },
            {"workflow": "super", "region": "USA", "objective": "x", "delay": -1},
            {"workflow": "unknown", "region": "USA", "objective": "x"},
        ]
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(ValueError):
                research_arguments(request)


class WorkbenchPlanTests(unittest.TestCase):
    def test_regular_plan_keeps_only_explicit_scope_constraints(self):
        workflow, args, primary = plan_arguments(
            {
                "workflow": "regular",
                "region": "USA",
                "dataset_ids": ["analyst10", "fundamental6"],
                "category": "Financial",
                "delay": 1,
                "universe": "TOP3000",
            }
        )
        self.assertEqual(workflow, "regular")
        self.assertIsNone(primary)
        self.assertEqual(
            args,
            [
                "plan-regular",
                "--region=USA",
                "--delay=1",
                "--dataset=analyst10",
                "--dataset=fundamental6",
                "--category=Financial",
                "--universe=TOP3000",
            ],
        )

    def test_super_plan_uses_native_platform_selection_preflight(self):
        workflow, args, primary = plan_arguments(
            {
                "workflow": "super",
                "region": "USA",
                "objective": "selection research",
                "delay": 1,
            }
        )
        self.assertEqual(workflow, "super")
        self.assertIsNone(primary)
        self.assertEqual(
            args,
            [
                "plan-super",
                "--region=USA",
                "--objective=selection research",
                "--delay=1",
            ],
        )

    def test_optimization_plan_pins_the_source_alpha(self):
        workflow, args, primary = plan_arguments(
            {
                "workflow": "optimization",
                "alpha_id": "YPaepL9o",
                "objective": "reduce turnover",
                "region": "USA",
            }
        )
        self.assertEqual(workflow, "optimization")
        self.assertEqual(primary, "YPaepL9o")
        self.assertEqual(
            args,
            [
                "plan-optimization",
                "--alpha-id=YPaepL9o",
                "--objective=reduce turnover",
                "--region=USA",
            ],
        )

    def test_preflight_rejects_ambiguous_or_unsupported_scope(self):
        invalid = [
            {"workflow": "regular", "region": "USA", "dataset_ids": []},
            {
                "workflow": "regular",
                "region": "USA",
                "dataset_ids": ["analyst10", "analyst10"],
            },
            {"workflow": "regular", "region": "USA", "delay": 0},
            {
                "workflow": "super",
                "region": "USA",
                "objective": "x",
                "dataset_ids": ["analyst10"],
            },
            {"workflow": "optimization", "alpha_id": "A", "surprise": True},
        ]
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(ValueError):
                plan_arguments(request)

    def test_planning_does_not_resolve_roles_or_start_execution(self):
        workspace = Mock()
        app = workspace.open.return_value
        app.plan.return_value = {"status": "planned"}
        request = {"workflow": "regular", "region": "USA", "dataset_ids": ["a", "b"]}
        status, _ = WorkbenchCommands(workspace).execute("/api/plan", request, None)
        self.assertEqual(status, 200)
        self.assertEqual(app.plan.call_args.args[0].dataset, ["a", "b"])
        app.start.assert_not_called()
        app.selection.assert_not_called()

    def test_launch_preserves_operation_and_slots_outside_model_selection(self):
        workspace = Mock()
        app = workspace.open.return_value
        request = {
            "workflow": "regular",
            "region": "USA",
            "objective": "research",
            "simulation_slots": 3,
            "max_batches": 2,
            "dataset_ids": ["demo"],
            "operation_id": "a" * 32,
            "task_name": "今日研究",
            "lead": "one",
            "executor": "two",
        }
        app.start.return_value = {"replayed": False}
        status, _ = WorkbenchCommands(workspace).execute("/api/launch", request, None)
        self.assertEqual(status, 202)
        self.assertEqual(app.start.call_args.args[1], {"lead": "one", "executor": "two"})
        args = app.start.call_args.args[0]
        self.assertEqual((args.region, args.dataset, args.max_batches), ("USA", ["demo"], 2))
        self.assertEqual(args.simulation_slots, 3)
        # The explicit value is part of the original request. The fallback applies only on omission.
        self.assertEqual(
            app.start.call_args.kwargs,
            {"operation_id": "a" * 32, "task_name": "今日研究", "slots": 8, "entry": "http",
             "confirm_duplicate_of": None},
        )
        commands = WorkbenchCommands(workspace)
        commands.execute("/api/launch", {**request, "confirm_duplicate_of": "b" * 32}, None)
        self.assertEqual(app.start.call_args.kwargs["confirm_duplicate_of"], "b" * 32)
        self.assertFalse(hasattr(app.start.call_args.args[0], "confirm_duplicate_of"))
        with self.assertRaises(ValueError):
            commands.execute("/api/plan", dict(region="USA", confirm_duplicate_of="b" * 32), None)


class TaskAuthorizationTests(unittest.TestCase):
    def test_unassigned_campaign_cannot_authorize_adoption_or_deletion(self):
        workspace = Mock()
        app = workspace.open.return_value
        commands = WorkbenchCommands(workspace)
        for action, reason in (("adopt", "未知任务动作"), ("delete", "缺少任务 ID")):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, reason):
                commands.execute("/api/research", {"action": action, "id": "orphan"}, None)
        with self.assertRaisesRegex(ValueError, "未知任务动作"):
            commands.execute("/api/tasks", dict(action="adopt", task_id="original", launch_id="launch",
                                                 revision="current"), None)
        app.supervisor.current.assert_not_called()
        workspace.database.remove.assert_not_called()
        app.start.assert_not_called()

    def test_stale_identity_prevents_every_task_action(self):
        from alpha_research.application.database_supervisor import DatabaseSupervisor
        from alpha_research.domain.task_execution import TaskStorageError

        workspace = Mock()
        reader, writer = Mock(), Mock()
        reader.inspect.return_value = {"launch_id": "current", "revision": "new"}
        # A continuation checks the immutable action receipt before rejecting a stale generation.
        writer.requeue.side_effect = TaskStorageError("TASK_CHANGED")
        supervisor = DatabaseSupervisor(reader, writer, "fixture", Mock())
        workspace.open.return_value.supervisor = supervisor
        workspace.controls.side_effect = lambda: nullcontext(supervisor.controls)
        workspace.observer.return_value = supervisor
        workspace.database.reader = reader
        for action in ("stop", "resume", "recover", "delete", "rename"):
            request = dict(action=action, task_id="original", launch_id="previous", revision="stale")
            if action == "resume":
                request["action_id"] = "c" * 32
            if action == "rename":
                request["task_name"] = "new name"
            with self.subTest(action=action), self.assertRaisesRegex(TaskStorageError, "TASK_CHANGED"):
                WorkbenchCommands(workspace).execute("/api/tasks", request, None)
        self.assertEqual(workspace.controls.call_count, 2)
        workspace.open.assert_called_once_with(None)
        writer.stop.assert_not_called()
        writer.rename.assert_not_called()
        writer.requeue.assert_called_once()
        self.assertEqual(writer.requeue.call_args.args[0]["revision"], "stale")
        writer.claim.assert_not_called()
        workspace.database.remove.assert_not_called()


class ManualRecordValidationTests(unittest.TestCase):
    def test_project_records_reject_duplicate_ids_and_non_finite_values(self):
        valid_case = {
            "id": "same",
            "name": "USA Regular",
            "workflow": "regular",
            "region": "USA",
            "phase": "scope",
            "ppa": False,
        }
        duplicate = {
            "version": 1,
            "cases": [valid_case, dict(valid_case)],
            "alphas": [],
        }
        non_finite = {
            "version": 1,
            "cases": [
                {
                    "id": "case-1",
                    "name": "USA Regular",
                    "workflow": "regular",
                    "region": "USA",
                    "phase": "scope",
                    "metric": float("nan"),
                }
            ],
            "alphas": [],
        }
        with self.assertRaisesRegex(ValueError, "重复"):
            validate_workbench_records(duplicate)
        with self.assertRaisesRegex(ValueError, "无法保存"):
            validate_workbench_records(non_finite)
