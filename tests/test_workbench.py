"""Browser request translation, planning permission and manual record validation."""

import unittest
from contextlib import nullcontext
from unittest.mock import Mock

from alpha_research.application.research_requests import resolve_request
from alpha_research.application.task_recovery import TaskObservation
from workbench.api.requests import launch_request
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

    def test_launch_resolves_user_scope_and_budgets_for_each_workflow(self):
        cases = (
            ("regular", "run-campaign", dict(region="USA", objective="quality", max_batches=2, ppa=True,
                dataset_ids=["analyst10", "fundamental6"], category="Financial", delay=1, universe="TOP3000")),
            ("super", "run-super", dict(region="USA", objective="selection research", delay=1, max_iterations=4)),
            ("optimization", "run-optimization", dict(alpha_id="YPaepL9o", objective="reduce turnover",
                                                     region="USA", max_iterations=3)),
        )
        for workflow, command, data in cases:
            with self.subTest(workflow=workflow):
                original = dict(data, workflow=workflow)
                kind, args = launch_request(original, planning=False)
                self.assertEqual((kind, args.command), (workflow, command))
                request = resolve_request(args, {})
                self.assertEqual((request.workflow, request.objective, request.region),
                                 (workflow, data["objective"], "USA"))
                if workflow == "regular":
                    self.assertEqual(request.dataset_ids, ("analyst10", "fundamental6"))
                    self.assertEqual((request.category, request.delay, request.universe, request.max_batches,
                                      request.ppa_profile), ("Financial", 1, "TOP3000", 2, True))
                    self.assertEqual(original["dataset_ids"], list(request.dataset_ids))
                else:
                    self.assertEqual(request.max_iterations, data["max_iterations"])
                    if workflow == "super":
                        self.assertEqual(request.delay, 1)
                    else:
                        self.assertEqual(request.source_alpha_id, "YPaepL9o")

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
                launch_request(request, planning=False)


class WorkbenchPlanTests(unittest.TestCase):
    def test_planning_preserves_explicit_scope_without_launch_defaults(self):
        workspace = Mock()
        commands = WorkbenchCommands(workspace)
        app = workspace.open.return_value
        app.plan.return_value = {"status": "planned"}
        for workflow, data in (
            ("regular", dict(region="USA", dataset_ids=["analyst10", "fundamental6"],
                             category="Financial", universe="TOP3000")),
            ("super", dict(region="USA", objective="selection research", delay=0)),
            ("optimization", dict(alpha_id="YPaepL9o", objective="reduce turnover", region="USA")),
            ("optimization", dict(alpha_id="source")),
        ):
            with self.subTest(workflow=workflow, scope=data):
                status, result = commands.execute("/api/plan", dict(data, workflow=workflow), None)
                self.assertEqual((status, result), (200, {"status": "planned"}))
                args = app.plan.call_args.args[0]
                self.assertEqual(args.command, "plan-" + workflow)
                for key, value in data.items():
                    self.assertEqual(getattr(args, "dataset" if key == "dataset_ids" else key), value)
                if workflow == "regular":
                    self.assertEqual(args.delay, 1)
                self.assertFalse(hasattr(args, "max_iterations"))
        app.start.assert_not_called()

    def test_preflight_rejects_ambiguous_or_unsupported_scope(self):
        invalid = [
            dict(region="USA", delay=0), dict(region="USA", category="  "), dict(region="USA", universe=42),
            dict(workflow="super", region="USA", objective="x", dataset_ids=["analyst10"]),
            dict(workflow="super", region="USA", objective="x", delay=-1),
            dict(workflow="super", region="USA", objective="x", delay=False),
            dict(workflow="optimization", alpha_id="A", surprise=True),
            dict(workflow="optimization", alpha_id="A", region="USA\x00"),
            dict(workflow="optimization", alpha_id="A", objective=[]),
        ]
        workspace = Mock()
        commands = WorkbenchCommands(workspace)
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(ValueError):
                commands.execute("/api/plan", request, None)
        workspace.open.assert_not_called()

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
        app.supervisor.resume.assert_not_called()
        workspace.database.remove.assert_not_called()
        app.start.assert_not_called()

    def test_stale_identity_prevents_every_task_action(self):
        from alpha_research.application.task_supervisor import TaskSupervisor
        from alpha_research.domain.task_execution import TaskStorageError

        workspace = Mock()
        reader, writer = Mock(), Mock()
        reader.inspect.return_value = {"launch_id": "current", "revision": "new"}
        # A continuation checks the immutable action receipt before rejecting a stale generation.
        writer.requeue.side_effect = TaskStorageError("TASK_CHANGED")
        supervisor = TaskSupervisor(reader, writer, "fixture", Mock())
        workspace.open.return_value.supervisor = supervisor
        workspace.controls.side_effect = lambda: nullcontext(supervisor.controls)
        workspace.observer.return_value = TaskObservation(reader)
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
