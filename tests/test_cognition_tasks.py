"""Regression contracts for cognition tasks."""

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from alpha_research.application.cognition_execution import (
    CognitionStopped,
    StoppablePublisher,
)
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.capacity import (
    SlotAdmissionError,
    SlotAllocator,
    can_allocate,
)
from tests.catalog_case import FIELDS
from tests.profile_case import ProfileCase


class CognitionAdmissionTests(ProfileCase):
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
        self.preview()
        for bad in (dict(allow_model_call=False), dict(workflow="optimization")):
            with self.assertRaises(ValueError):
                self.accept(**bad)

    def test_recovery_keeps_original_command(self):
        self.preview()
        task = self.accept()
        self.assertEqual(self.accept(), task)
        with self.assertRaises(ValueError):
            self.accept(operation_id=uuid4().hex)

    def test_workbench_start_requires_explicit_model_permission(self):
        from workbench.application.commands import WorkbenchCommands

        self.preview()
        app = SimpleNamespace(
            accept=lambda request: self.profiles.accept(request, self.snapshot, self.workspace)
        )
        commands = WorkbenchCommands(SimpleNamespace(open=lambda credentials: app))
        with self.assertRaises(ValueError):
            commands.execute("/api/intelligence/tasks", dict(self.auth, allow_model_call=False), None)
        code, row = commands.execute("/api/intelligence/tasks", self.auth, None)
        self.assertEqual((code, row["workflow"]), (202, "data_cognition"))

    def test_terminal_projection_is_not_a_simulation_receipt(self):
        report = self.execute()
        self.assertEqual(report["processed"], 2)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.simulation_intent WHERE account_id=%s"), 0)


class FrozenCognitionTests(ProfileCase):
    def test_changed_plan_digest_is_rejected_before_model_invocation(self):
        self.preview()
        self.activate()
        self.auth["plan_sha256"] = "b" * 64
        with self.assertRaises((TaskStorageError, ValueError)):
            self.build()
        self.assertFalse(self.invocations)

    def test_hints_are_frozen_once_not_reloaded_on_resume(self):
        self.preview()
        task = self.accept()
        self.fields[0]["description"] = "Later hint"
        self.refresh(FIELDS)
        self.assertEqual(self.accept(), task)
        self.activate()
        self.assertEqual(self.build()["processed"], 2)

    def test_admission_rejects_wrong_plan_digest(self):
        self.preview()
        self.assertEqual(self.plan["planned_items"], 2)
        with self.assertRaises(ValueError):
            self.accept(plan_sha256="a" * 64)

    def test_stop_and_absent_admission_prevent_catalog(self):
        self.stopped()

    def test_frozen_port_and_publication_respect_stop(self):
        publisher = Mock()
        with self.assertRaises(CognitionStopped):
            StoppablePublisher(publisher, lambda: True).publish(None, {}, expected=None)
        publisher.publish.assert_not_called()
        self.stopped()
