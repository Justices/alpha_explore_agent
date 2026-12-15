"""Offline tests for shared HTTP authentication and the bounded field pipeline."""

from alpha_research.integrations.brain.runtime.collector import SimulationCollector
from alpha_research.integrations.brain.runtime.workspace import CaseWorkspace

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests.runtime_fixture import RuntimeFixture
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.batch_context import BatchContext
from alpha_research.workflows.regular.field_pipeline import (
    FieldPipelineFactory,
    research_slots,
)
from alpha_research.workflows.regular.errors import ResearchError
from workbench.api.requests import campaign_arguments


class SimulationPoolTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.client = Mock()
        self.runtime = RuntimeFixture(self.root, client=self.client)
        self.runtime.account.identity.namespace = Mock(return_value="account-a")

    def marker(self, index, *, account="account-a", complete=False):
        base = (
            self.root / "platform" / "cases" / "case" / "sessions" / "run" / "batches"
        )
        marker = base / f"batch{index}.post_started.json"
        digest = f"request-{index}"
        atomic_write_json(
            marker,
            {
                "request_sha256": digest,
                "account_namespace": account,
                "submission_keys": [f"{index:064x}"],
            },
        )
        if complete:
            atomic_write_json(
                base / f"batch{index}.progress.json",
                {"status": "COMPLETE", "request_sha256": digest},
            )
        return marker

    def test_durable_slot_count_and_ninth_post_refusal(self):
        for i in range(8):
            self.marker(i)
        self.marker(20, account="other")
        self.marker(21, complete=True)
        self.assertEqual(
            self.runtime.task.capacity.snapshot(),
            {"limit": 8, "pending": 8, "available": 0},
        )
        paths = {
            name: self.root / f"new.{name}.json"
            for name in ("post_started", "progress")
        }
        self.runtime.account.history.payloads = Mock(
            return_value=[
                {"type": "SUPER", "settings": {}, "selection": "x", "combo": "y"}
            ]
        )
        self.runtime.account.transport.request = Mock()
        # Capacity is checked before writing a new durable POST marker.
        with self.assertRaisesRegex(PlatformError, "eight simulation slots"):
            self.runtime.services.submission._post_prepared(
                {"type": "SUPER"}, paths, {"request_sha256": "r", "receipt_sha256": "s"}
            )
        self.runtime.account.transport.request.assert_not_called()
        self.assertFalse(paths["post_started"].exists())
        # Completion releases exactly one durable slot; foreign accounts do not count.
        self.marker(0, complete=True)
        self.assertEqual(self.runtime.task.capacity.snapshot()["available"], 1)

    def test_polling_workers_share_client_and_collect_first_completed(self):
        slow = Event()
        fast = Event()
        self.addCleanup(slow.set)
        self.addCleanup(fast.set)

        def finish(worker, request, paths, progress):
            self.assertIs(worker.transport.client, self.client)
            self.assertEqual(worker.workspace.case_key, request["case_key"])
            event = slow if request["batch_id"] == "slow" else fast
            if not event.wait(5):
                raise RuntimeError("fixture timed out")
            return {"results": [{"alpha_id": request["batch_id"]}]}

        with (
            patch.object(SimulationCollector, "finish", finish),
            patch.object(
                CaseWorkspace, "metadata", return_value={"status": "SUBMITTED"}
            ),
        ):
            first = self.runtime.enqueue(
                {
                    "case_key": "one",
                    "run_id": "r1",
                    "batch_id": "slow",
                    "label": "production",
                },
                {},
                {},
            )
            second = self.runtime.enqueue(
                {
                    "case_key": "two",
                    "run_id": "r2",
                    "batch_id": "fast",
                    "label": "production",
                },
                {},
                {},
            )
            try:
                fast.set()
                result = self.runtime.task.jobs.collect(
                    {"job_ids": [first["job_id"], second["job_id"]], "wait_seconds": 3}
                )
                self.assertEqual(result["job_id"], second["job_id"])
                self.assertEqual(result["status"], "COMPLETE")
                self.assertIn(first["job_id"], self.runtime.task.jobs._futures)
            finally:
                slow.set()
                fast.set()
                self.runtime.close()

    def test_shared_session_authenticates_once_under_concurrency(self):
        session = Mock()
        session.post.return_value = SimpleNamespace(status_code=201)
        session.request.return_value = SimpleNamespace(status_code=200)
        client = BrainHttpClient(
            session=session,
            credentials={"username": "offline@example.invalid", "password": "fixture"},
        )
        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(
                    pool.map(lambda _: client.request("GET", "/alphas"), range(32))
                )
            self.assertEqual(len(results), 32)
            self.assertEqual(session.post.call_count, 1)
            self.assertEqual(session.request.call_count, 32)
        finally:
            client.close()

    def test_post_401_is_never_replayed(self):
        session = Mock()
        session.post.return_value = SimpleNamespace(status_code=201)
        session.request.side_effect = [
            SimpleNamespace(status_code=401),
            SimpleNamespace(status_code=200),
        ]
        client = BrainHttpClient(
            session=session,
            credentials={"username": "offline@example.invalid", "password": "fixture"},
        )
        try:
            self.assertEqual(
                client.request("POST", "/simulations", json={}).status_code, 401
            )
            self.assertEqual(session.request.call_count, 1)
            client.request("GET", "/alphas")
            self.assertEqual(session.post.call_count, 2)
            self.assertEqual(session.request.call_count, 2)
        finally:
            client.close()


class FieldPipelineTests(unittest.TestCase):
    def test_publisher_commits_groups_and_applies_backpressure(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            agent = Mock(stop_flag=None, simulation_slots=2)
            self.addCleanup(patch.stopall)
            patch(
                "alpha_research.workflows.regular.field_pipeline.producer.platform_settings",
                return_value={"delay": 1},
            ).start()
            patch(
                "alpha_research.workflows.regular.field_pipeline.groups.platform_settings",
                return_value={"delay": 1},
            ).start()
            agent.gateway.supports_deferred_simulations = True
            ctx = BatchContext.from_record(
                root / "20261129_120000_00000000",
                {
                    "dataset_id": "data",
                    "scope": {"region": "USA", "delay": 1, "universe": "TOP3000"},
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
            )
            pipeline = FieldPipelineFactory(
                gateway=agent.gateway,
                simulation=agent.simulation,
                simulation_cache=agent.simulation_cache,
                batches=agent.batches,
                recovery=agent.recovery,
                case_evidence=agent.case_evidence,
                stop_flag=agent.stop_flag,
                slots=agent.simulation_slots,
            ).create(root / "20261129_120000_00000000", ctx)
            variants = [{"expression": f"rank(field{i})"} for i in range(17)]
            validation = {item["expression"]: {"verdict": "PASS"} for item in variants}
            enqueued = []

            def enqueue(entry):
                # Parent index and group are durable before each enqueue.
                plan = read_json(pipeline.producer.repository.plan_path)
                self.assertIn(entry, plan["groups"])
                path, group = pipeline.producer.repository.load_group(entry)
                self.assertTrue(path.is_file())
                enqueued.append(len(group["variants"]))

            with (
                patch.object(pipeline.dispatcher, "enqueue", side_effect=enqueue),
                patch.object(pipeline.dispatcher, "collect"),
            ):
                pipeline.producer.publish(
                    target_fields=["a"],
                    variants=variants[:7],
                    validation=validation,
                    failures=[],
                )
                self.assertEqual(enqueued, [])
                pipeline.producer.publish(
                    target_fields=["a"],
                    variants=variants[:16],
                    validation=validation,
                    failures=[],
                )
                pipeline.producer.publish(
                    target_fields=["a"],
                    variants=variants,
                    validation=validation,
                    failures=[],
                    final=True,
                )
                pipeline.dispatcher.drain()
                self.assertEqual(enqueued, [8, 8, 1])
            self.assertTrue(
                read_json(pipeline.producer.repository.plan_path)["generation_complete"]
            )
            pipeline.dispatcher.jobs = {"one": root / "one", "two": root / "two"}
            agent.gateway.call.return_value = {"limit": 8, "available": 1}

            def collect(**kwargs):
                pipeline.dispatcher.jobs.pop("two")

            with patch.object(
                pipeline.dispatcher, "collect", side_effect=collect
            ) as mocked:
                pipeline.dispatcher.wait_slot()
                mocked.assert_called_once_with(wait_seconds=2)
            self.assertEqual(len(pipeline.dispatcher.jobs), 1)

    def test_invalid_allocations_are_rejected_in_runtime_and_workbench(self):
        for value in (0, 9, True, "bad"):
            with self.assertRaises(ResearchError):
                research_slots(value)
        for value in (0, 9, True, "8"):
            with self.assertRaises(ValueError):
                campaign_arguments(
                    {"region": "USA", "objective": "fixture", "simulation_slots": value}
                )
        self.assertIn(
            "--simulation-slots=4",
            campaign_arguments(
                {"region": "USA", "objective": "fixture", "simulation_slots": 4}
            ),
        )


if __name__ == "__main__":
    unittest.main()
