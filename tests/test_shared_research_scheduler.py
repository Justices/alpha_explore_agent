"""Regression contracts for shared research scheduler."""

from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from tests.campaign_case import CampaignCase


class SharedSchedulerTests(CampaignCase):
    def test_full_reservations_only(self):
        first, _ = self.start(self.register(slots=3))
        second, _ = self.start(self.register(slots=4))
        waiting = self.register(slots=2)
        with self.assertRaises(TaskStorageError):
            self.claim(waiting)
        self.assertEqual(self.occupied(), 7)
        unchanged = self.reader.inspect(waiting["task_id"])
        self.assertEqual(unchanged["status"], "queued")
        self.assertIsNone(unchanged["reserved_slots"])
        self.finish(first, "unresolved")
        admitted = self.claim(waiting)
        self.assertEqual(admitted["reserved_slots"], 2)
        self.assertEqual(self.occupied(), 6)
        self.assertEqual(self.reader.inspect(second["task_id"])["reserved_slots"], 4)
        self.writer.control_queue("pause", self.lease.hex)
        with self.assertRaises(TaskStorageError):
            self.claim(self.register(slots=1))
        self.assertEqual(self.occupied(), 6)

    def test_unknown_slots_are_not_reallocated(self):
        original = self.blocked(slots=2)
        closed = self.finish(self.task, "unresolved")
        self.assertEqual(self.occupied(), 1)
        self.start(self.register(slots=6))
        self.assertEqual(self.occupied(), 7)
        waiting = self.register(slots=2)
        with self.assertRaises(TaskStorageError):
            self.claim(waiting)
        with self.assertRaises(TaskStorageError):
            self.writer.requeue(closed, action_id=uuid4().hex, command="reconcile")
        self.assertEqual(self.reader.recovery(closed)["pending_groups"], 1)
        self.assertEqual(self.occupied(), 7)
        recovered = self.claim(self.writer.requeue(closed, action_id=uuid4().hex, command="resume"))
        self.assertEqual(recovered["reserved_slots"], 2)
        self.assertEqual(self.occupied(), 8)
        self.assertEqual(self.current()["attempt_id"], original["attempt_id"])
        self.assertEqual(self.current()["attempt_status"], "UNKNOWN")
        self.assertEqual(self.attempts(), 1)

    def test_registered_tasks_have_distinct_ids_and_no_initial_occupancy(self):
        first = self.register()
        other = self.register()
        self.assertNotEqual(first["task_id"], other["task_id"])
        self.assertEqual(self.occupied(), 0)


class AsyncConsumerTests(CampaignCase):
    def test_publisher_does_not_wait_for_consumer_to_finish(self):
        self.additional_groups = {"sibling": "z"}
        self.submit()
        next_group = self.publish("z", key="sibling")
        self.assertEqual(next_group["status"], "PUBLISHED")
        self.assertEqual(self.current()["attempt_status"], "SUBMITTED")
