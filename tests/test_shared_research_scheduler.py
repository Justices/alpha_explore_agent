"""Offline first-version contracts: no platform calls or model calls."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from alpha_research.state.capacity import (
    SlotAllocator,
    SlotAdmissionError,
    can_allocate,
    effective_capacity,
)
from alpha_research.state.task_workspace import task_identity
from alpha_research.state.workspaces import WorkspaceRegistry
from alpha_research.workflows.regular.batch_context import BatchContext
from alpha_research.workflows.regular.field_pipeline import FieldPipelineFactory
from alpha_research.state.store import read_json


class SharedSchedulerTests(unittest.TestCase):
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

    def test_workspace_identity(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            task = "a" * 32
            self.assertEqual(
                task_identity(WorkspaceRegistry(root).load(task).root), (root, task)
            )


class AsyncConsumerTests(unittest.TestCase):
    def test_publisher_does_not_wait_for_consumer_to_finish(self):
        with TemporaryDirectory() as directory:
            agent = Mock(stop_flag=None, simulation_slots=1)
            agent.gateway.supports_deferred_simulations = True
            self.addCleanup(patch.stopall)
            patch(
                "alpha_research.workflows.regular.field_pipeline.producer.platform_settings",
                return_value={"delay": 1},
            ).start()
            pipeline = FieldPipelineFactory(
                gateway=agent.gateway,
                simulation=agent.simulation,
                simulation_cache=agent.simulation_cache,
                batches=agent.batches,
                recovery=agent.recovery,
                case_evidence=agent.case_evidence,
                stop_flag=agent.stop_flag,
                slots=agent.simulation_slots,
            ).create(
                Path(directory) / "20261129_120000_00000000",
                BatchContext.from_record(
                    Path(directory) / "20261129_120000_00000000",
                    {
                        "scope": {"region": "USA", "delay": 1, "universe": "TOP3000"},
                        "dataset_id": "fixture",
                        "objective": "fixture",
                        "research_id": "fixture",
                        "research_type": "REGULAR",
                        "platform_case_key": "fixture",
                        "platform_run_id": "fixture",
                        "started_at": "fixture",
                        "dataset_selection": {},
                        "fields": [],
                        "operators": [],
                        "operator_catalog": [],
                    },
                ),
            )
            entered, release = Event(), Event()

            def consume(entry):
                self.assertIn(
                    entry, read_json(pipeline.producer.repository.plan_path)["groups"]
                )
                entered.set()
                if not release.wait(5):
                    raise AssertionError("producer did not advance")

            # The factory deliberately prefills two groups per slot. Exercise
            # the real watermark instead of expecting dispatch after one group.
            variants = [{"expression": f"rank(x{i})"} for i in range(17)]
            validation = {x["expression"]: {"verdict": "PASS"} for x in variants}
            with (
                patch.object(
                    pipeline.dispatcher, "enqueue", side_effect=consume
                ) as mocked,
                patch.object(pipeline.dispatcher, "collect"),
            ):
                try:
                    pipeline.producer.publish(
                        target_fields=["x"],
                        variants=variants[:16],
                        validation=validation,
                        failures=[],
                    )
                    self.assertTrue(entered.wait(2))
                    pipeline.producer.publish(
                        target_fields=["x"],
                        variants=variants,
                        validation=validation,
                        failures=[],
                        final=True,
                    )
                    self.assertTrue(
                        read_json(pipeline.producer.repository.plan_path)[
                            "generation_complete"
                        ]
                    )
                finally:
                    release.set()
                    pipeline.dispatcher.drain()
                self.assertEqual(mocked.call_count, 3)


if __name__ == "__main__":
    unittest.main()
