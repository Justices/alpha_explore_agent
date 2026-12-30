"""Regression contracts for simulation pipeline."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.client import BrainHttpClient
from tests.simulation_case import SimulationCase


class SimulationPoolTests(SimulationCase):
    def test_durable_slot_count_and_ninth_post_refusal(self):
        task,_=self.start(self.register(slots=8))
        with self.assertRaises(TaskStorageError):
            self.claim(self.register(slots=1))
        self.assertEqual(self.occupied(),8)
        self.assertEqual(task["reserved_slots"],8)

    def test_group_keeps_variant_order_without_reposting(self):
        self.children(second="COMPLETE")
        self.assertEqual([r["alpha_id"] for r in self.again()["results"]],["Z","A"])
        self.assertEqual(len(self.posts),1)


class FieldPipelineTests(SimulationCase):
    def test_publisher_commits_groups_and_applies_backpressure(self):
        self.additional_groups = {"two": "z"}
        self.scenario(slots=1)
        self.groups.submit(self.grant,self.stage())
        second=self.stage("z",key="two")
        self.refuse(second)
        self.assertEqual(self.queue()["published_groups"],2)

    def test_invalid_allocations_are_rejected_in_runtime_and_workbench(self):
        for value in (0,9,True,1.1):
            with self.assertRaises(ValueError):
                self.register(slots=value)
        self.assertFalse(self.reader.waiting())


class SessionAuthenticationTests(TestCase):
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
