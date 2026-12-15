"""Offline measurements of the actual client/transport with synthetic HTTP."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import json

from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.runtime.transport import BrainTransport
from alpha_research.integrations.brain.runtime.observations import (
    RuntimeObservations, observation_scope, bind_observations, record_observation,
)


class RuntimeObservationTests(TestCase):
    def test_real_client_counts_physical_requests_separate_from_transport_retries(self):
        session = Mock()
        session.post.return_value = SimpleNamespace(status_code=201)
        session.request.side_effect = [
            SimpleNamespace(status_code=429, headers={"Retry-After": "0"}),
            SimpleNamespace(status_code=200, headers={}),
        ]
        client = BrainHttpClient(session=session, credentials={
            "username": "fixture-user", "password": "fixture-pass"})
        self.addCleanup(client.close)
        transport = BrainTransport(client, retry_delays=(0,))
        observations = RuntimeObservations()
        with (observation_scope(observations),
              patch("alpha_research.integrations.brain.runtime.transport.time.sleep")):
            self.assertEqual(transport.request("GET", "/alphas/PRIVATE_ALPHA").status_code, 200)
        rows = observations.snapshot()
        counts = {(r["kind"], r["endpoint"]): r for r in rows}
        self.assertEqual(counts["http_request", "AUTHENTICATION"]["count"], 1)
        self.assertEqual(counts["http_request", "ALPHA_DETAILS"]["count"], 2)
        self.assertEqual(counts["http_request", "ALPHA_DETAILS"]["http_429"], 1)
        self.assertEqual(counts["transport_attempt", "ALPHA_DETAILS"]["count"], 2)
        self.assertEqual(counts["transport_operation", "ALPHA_DETAILS"]["count"], 1)
        self.assertEqual(counts["retry_wait", "ALPHA_DETAILS"]["count"], 1)
        self.assertEqual(counts["session_lock_wait", "ALPHA_DETAILS"]["count"], 2)
        self.assertNotIn("PRIVATE_ALPHA", json.dumps(rows))
        self.assertNotIn("fixture-pass", json.dumps(rows))
        self.assertNotIn("fixture-user", json.dumps(rows))
        self.assertEqual(session.request.call_count, 2)

    def test_explicit_worker_metric_ownership_does_not_leak_between_tasks(self):
        first, second = RuntimeObservations(), RuntimeObservations()
        def observe():
            record_observation("transport_attempt", "GET", "/alphas/A", 2)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with observation_scope(first):
                pool.submit(bind_observations(observe)).result()
            with observation_scope(second):
                pool.submit(bind_observations(observe)).result()
                pool.submit(bind_observations(observe)).result()
            # Executor thread must not retain the previous task context.
            pool.submit(observe).result()
        self.assertEqual(first.snapshot()[0]["count"], 1)
        self.assertEqual(second.snapshot()[0]["count"], 2)
