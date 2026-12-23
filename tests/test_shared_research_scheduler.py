"""Regression contracts for shared research scheduler."""

from alpha_research.state.capacity import (
    SlotAdmissionError,
    SlotAllocator,
    can_allocate,
    effective_capacity,
)
from tests.campaign_case import CampaignCase


class SharedSchedulerTests(CampaignCase):
    def test_full_reservations_only(self):
        pool = SlotAllocator()
        pool.acquire("a", 3, timeout=0)
        pool.acquire("b", 4, timeout=0)
        with self.assertRaises(SlotAdmissionError):
            pool.acquire("c", 2, timeout=0)
        self.assertEqual(pool.snapshot()["reserved"], 7)
        pool.release("a")
        pool.acquire("c", 2, timeout=0)
        self.assertEqual(pool.snapshot()["allocations"], {"b": 4, "c": 2})
        pool.close()
        with self.assertRaises(SlotAdmissionError):
            pool.acquire("d", 1, timeout=0)

    def test_unknown_slots_are_not_reallocated(self):
        platform = {"pending": 5, "by_task": {"orphan": 3, "a": 2}}
        allocations = {"a": 4}
        self.assertEqual(effective_capacity(allocations, platform), 1)
        self.assertFalse(can_allocate("new", 2, allocations, platform))
        self.assertTrue(can_allocate("orphan", 3, allocations, platform))
        self.assertFalse(can_allocate("orphan", 5, allocations, platform))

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
