"""Offline task-admission, evidence and recovery contracts for cognition."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from alpha_research.application.cognition_evidence import CognitionEvidence, evidence_path
from alpha_research.application.cognition_execution import FrozenPartition, CognitionStopped, StoppablePublisher
from alpha_research.application.service import ResearchApplication
from alpha_research.domain.cognition_tasks import CognitionTask, validate_cognition_admission
from alpha_research.orchestration.recovery.task_resume import TaskRecoveryPlanner
from alpha_research.state.capacity import SlotAllocator, SlotAdmissionError, can_allocate
from alpha_research.state.launch_lifecycle import project_outcome
from workbench.application.commands import WorkbenchCommands


COMMAND = ["cognition-data", "--region", "USA", "--delay", "0", "--universe", "TOP3000",
           "--dataset", "d1", "--allow-model-call"]
MODELS = {"lead": "fixture", "executor": "fixture", "profile_sha256": "a" * 64}
TASK = "b" * 32
LAUNCH = "c" * 32


class CognitionAdmissionTests(unittest.TestCase):
    def test_zero_slot_cognition_does_not_consume_remote_capacity(self):
        slots = SlotAllocator(8)
        slots.acquire("regular", 8, timeout=0)
        platform = {"pending": 8, "by_task": {"regular": 8}}
        self.assertTrue(can_allocate("data", 0, slots.snapshot()["allocations"], platform))
        slots.acquire("data", 0, cognition=True, timeout=0)
        slots.acquire("research", 0, cognition=True, timeout=0)
        self.assertEqual(slots.snapshot()["reserved"], 8)
        self.assertEqual(slots.snapshot()["allocations"]["data"], 0)
        self.assertFalse(can_allocate("third", 0, slots.snapshot()["allocations"], platform))
        with self.assertRaises(SlotAdmissionError):
            slots.acquire("third", 0, cognition=True, timeout=0)
        slots.release("data")
        slots.acquire("third", 0, cognition=True, timeout=0)
        with self.assertRaises(SlotAdmissionError):
            slots.acquire("illegal", 0, timeout=0)
        self.assertFalse(can_allocate("other", 1, slots.snapshot()["allocations"], platform))

    def test_explicit_authorization_and_workflow_boundary(self):
        validate_cognition_admission("data_cognition", COMMAND, MODELS, 0)
        for workflow, command, models, slots in (
                ("regular", COMMAND, MODELS, 0),
                ("data_cognition", COMMAND, MODELS, 1),
                ("research_cognition", COMMAND, MODELS, 0),
                ("data_cognition", COMMAND[:-1], MODELS, 0),
                ("data_cognition", COMMAND + ["--allow-brain-simulation"], MODELS, 0),
                ("data_cognition", COMMAND, None, 0)):
            with self.assertRaises(ValueError):
                validate_cognition_admission(workflow, command, models, slots)
        app = ResearchApplication(supervisor=None, queries=None, configuration=None,
                                  ownership=None, ownership_migration=None)
        with self.assertRaises(ValueError):
            app.start("regular", ["run-campaign"], MODELS, 0)

    def test_recovery_keeps_original_command(self):
        row = {"task_id": TASK, "workflow": "data_cognition", "args": COMMAND,
               "models": MODELS, "slots": 0}
        planner = TaskRecoveryPlanner()
        binding = SimpleNamespace(root=Path("."))
        self.assertEqual(planner.command(binding, row, TASK, "data_cognition"), (COMMAND, "data_cognition"))
        with self.assertRaises(ValueError):
            planner.command(binding, row, "other", "data_cognition")
        with self.assertRaises(ValueError):
            planner.cli_command(binding, row, SimpleNamespace(command_arguments=COMMAND + ["--sample-size", "2"]))

    def test_workbench_start_requires_explicit_model_permission(self):
        app = Mock()
        app.start.return_value = {"task_id": TASK}
        workspace = SimpleNamespace(arguments=(), root=Path("."), open=Mock(return_value=app))
        req = {"workflow": "data_cognition", "region": "USA", "delay": 0, "universe": "TOP3000",
               "dataset_id": "d1", "maximum": 10, "lead": "fixture", "executor": "fixture",
               "allow_model_call": True, "operation_id": TASK}
        with patch("workbench.application.commands.checked_selection", return_value=MODELS):
            result = WorkbenchCommands(workspace).start_cognition(req, None)
            self.assertEqual(result, (202, {"task_id": TASK}))
            workflow, command, selected, slots = app.start.call_args.args
            self.assertEqual((workflow, selected, slots), ("data_cognition", MODELS, 0))
            self.assertEqual(CognitionTask.parse(command).maximum, 10)
            with self.assertRaises(ValueError):
                WorkbenchCommands(workspace).start_cognition({**req, "allow_model_call": False}, None)
            WorkbenchCommands(workspace).start_cognition({**req, "include_field_semantics": True}, None)
            self.assertTrue(CognitionTask.parse(app.start.call_args.args[1]).include_field_semantics)
            WorkbenchCommands(workspace).start_cognition({**req, "include_dataset_semantics": True}, None)
            self.assertTrue(CognitionTask.parse(app.start.call_args.args[1]).include_dataset_semantics)
            with self.assertRaises(ValueError):
                WorkbenchCommands(workspace).start_cognition({**req, "include_dataset_semantics": "true"}, None)
            with self.assertRaises(ValueError):
                WorkbenchCommands(workspace).start_cognition({**req, "workflow": "research_cognition",
                    "include_field_semantics": True}, None)
            WorkbenchCommands(workspace).start_cognition({**req, "workflow": "research_cognition",
                "include_signal_patterns": True}, None)
            self.assertTrue(CognitionTask.parse(app.start.call_args.args[1]).include_signal_patterns)
        with self.assertRaises(ValueError):
            CognitionTask.parse(["cognition-data", "--region", "USA", "--delay", "1", "--universe", "TOP3000",
                "--category", "analyst", "--allow-model-call", "--include-field-semantics"])
        with self.assertRaises(ValueError):
            CognitionTask.parse(["cognition-data", "--region", "USA", "--delay", "1", "--universe", "TOP3000",
                "--category", "analyst", "--allow-model-call", "--include-dataset-semantics"])

    def test_terminal_projection_is_not_a_simulation_receipt(self):
        report = {"status": "PUBLISHED", "cognition_result_ref": "result.json",
                  "catalog_sha256": "d" * 64, "simulation_invoked": False,
                  "alpha_submission_invoked": False}
        result = project_outcome(0, json.dumps(report), "data_cognition", Path("."))
        self.assertEqual(result["status"], "exited")
        self.assertEqual(result["cognition_result_ref"], "result.json")
        self.assertFalse(result["simulation_invoked"])


class FrozenCognitionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workspace = self.root / "workspace"
        self.stop = self.root / "stop.flag"
        self.row = {"task_id": TASK, "workflow": "data_cognition", "args": COMMAND,
                    "active_args": COMMAND, "models": MODELS, "slots": 0,
                    "status": "running", "runtime_id": "runtime", "launch_id": LAUNCH}
        self.tasks = SimpleNamespace(root=self.root, load=lambda _: self.row,
                                     workspace=lambda _: self.workspace, stop_path=lambda _: self.stop)
        self.scope = CognitionTask.parse(COMMAND).scope
        self.partition = {"scope": self.scope, "rows": [{"id": "eps_revision"}],
                          "snapshot_sha256": "d" * 64,
                          "evidence": {"kind": "field_catalog", "scope": self.scope, "dataset_id": "d1",
                                       "sha256": "d" * 64, "retained": True}}
        self.catalog = SimpleNamespace(field_partition=Mock(return_value=self.partition),
                                       verify_catalog_evidence=Mock(return_value={"status": "VERIFIED_HISTORICAL"}))
        self.allocator = SlotAllocator(8)
        self.allocator.acquire(TASK, 0, cognition=True, timeout=0)
        self.service = CognitionEvidence(self.tasks, self.catalog, "runtime", self.allocator)

    def test_recovery_preserves_frozen_directory_and_rejects_tampering(self):
        first = self.service.freeze(task_id=TASK, launch_id=LAUNCH)
        self.row["launch_id"] = "e" * 32
        second = self.service.freeze(task_id=TASK, launch_id="e" * 32)
        self.assertEqual(first, second)
        self.catalog.field_partition.assert_called_once_with(**self.scope, dataset_id="d1", retain=True)
        self.catalog.verify_catalog_evidence.assert_called_once()
        with self.assertRaises(ValueError):
            self.service.freeze(task_id=TASK, launch_id=LAUNCH)
        path = evidence_path(self.workspace)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["partition"]["rows"] = []
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.service.freeze(task_id=TASK, launch_id="e" * 32)

    def test_hints_are_frozen_once_not_reloaded_on_resume(self):
        hints = Mock()
        hints.read.return_value = {"status": "AVAILABLE", "items": [{"id": "first"}]}
        service = CognitionEvidence(self.tasks, self.catalog, "runtime", self.allocator, hints=hints)
        first = service.freeze(task_id=TASK, launch_id=LAUNCH)
        hints.read.return_value = {"status": "AVAILABLE", "items": [{"id": "later"}]}
        self.row["launch_id"] = "e" * 32
        self.assertEqual(first, service.freeze(task_id=TASK, launch_id="e" * 32))
        record = json.loads(evidence_path(self.workspace).read_text(encoding="utf-8"))
        self.assertEqual(record["partition"]["knowledge_hints"]["items"], [{"id": "first"}])
        self.assertEqual(record["partition"]["cognition_schema_version"], 2)
        hints.read.assert_called_once()

    def test_field_semantics_task_freezes_v3_without_changing_legacy_tasks(self):
        self.row["args"] = COMMAND + ["--include-field-semantics"]
        self.row["active_args"] = self.row["args"]
        first = self.service.freeze(task_id=TASK, launch_id=LAUNCH)
        record = json.loads(evidence_path(self.workspace).read_text(encoding="utf-8"))
        self.assertEqual(record["partition"]["cognition_schema_version"], 3)
        self.assertEqual(record["partition"]["knowledge_hints"]["status"], "NOT_FOUND")
        self.row["launch_id"] = "e" * 32
        self.assertEqual(first, self.service.freeze(task_id=TASK, launch_id="e" * 32))

    def test_stop_and_absent_admission_prevent_catalog(self):
        self.stop.touch()
        with self.assertRaises(ValueError):
            self.service.freeze(task_id=TASK, launch_id=LAUNCH)
        self.stop.unlink()
        self.allocator.release(TASK)
        with self.assertRaises(ValueError):
            self.service.freeze(task_id=TASK, launch_id=LAUNCH)
        self.catalog.field_partition.assert_not_called()

    def test_frozen_port_and_publication_respect_stop(self):
        source = FrozenPartition(self.partition, CognitionTask.parse(COMMAND), lambda: False)
        self.assertEqual(source.field_partition(**self.scope, dataset_id="d1", retain=True), self.partition)
        with self.assertRaises(ValueError):
            source.field_partition(**self.scope, dataset_id="another", retain=True)
        with self.assertRaises(ValueError):
            source.field_partition(**self.scope, dataset_id="d1", retain=True, refresh=True)
        publisher = Mock()
        with self.assertRaises(CognitionStopped):
            StoppablePublisher(publisher, lambda: True).publish(None, {}, expected=None)
        publisher.publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
