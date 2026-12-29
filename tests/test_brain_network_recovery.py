"""Regression contracts for brain network recovery."""


import json
from unittest.mock import Mock, patch

import requests

from alpha_research.domain.platform_failures import CatalogRateLimitError
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError
from alpha_research.integrations.brain.runtime.transport import BrainTransport
from tests.simulation_case import SimulationCase


class Session:
    def __init__(self, outcomes):
        self.outcomes = iter(outcomes)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        outcome = next(self.outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def response(status=201):
    result = requests.Response()
    result.status_code = status
    result.headers["Location"] = "/simulations/original"
    return result


class NetworkRecoveryTests(SimulationCase):
    def transport(self, outcomes):
        session = Session(outcomes)
        client = BrainHttpClient(session=session)
        client.authenticated = True
        return BrainTransport(client), session

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_connection_timeout_cannot_replay_post_under_one_approval(self, sleep):
        transport, session = self.transport([requests.ConnectTimeout("private"), response()])
        with self.assertRaises(PlatformNetworkError) as caught:
            transport.request("POST", "/simulations", json={"regular": "rank(a)"})
        self.assertEqual(caught.exception.code, "CONNECTION_UNAVAILABLE")
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(session.calls[0][2]["json"], {"regular": "rank(a)"})
        sleep.assert_not_called()

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_post_read_timeout_is_not_retried(self, sleep):
        transport, session = self.transport([requests.ReadTimeout("private"), response()])
        with self.assertRaises(PlatformError):
            transport.request("POST", "/simulations", json={"regular": "rank(a)"})
        self.assertEqual(len(session.calls), 1)
        sleep.assert_not_called()

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_connection_timeout_does_not_consume_the_next_post_outcome(self, sleep):
        transport, session = self.transport([
            requests.ConnectTimeout(), requests.ReadTimeout(), response(),
        ])
        with self.assertRaises(PlatformError) as caught:
            transport.request("POST", "/simulations")
        self.assertIsInstance(caught.exception.__cause__, requests.ConnectTimeout)
        self.assertEqual(len(session.calls), 1)
        self.assertIsInstance(next(session.outcomes), requests.ReadTimeout)
        sleep.assert_not_called()

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_exhausted_read_connection_retries_have_safe_network_code(self, sleep):
        transport, session = self.transport([requests.ConnectTimeout("private")] * 4)
        with self.assertRaises(PlatformError) as caught:
            transport.request("GET", "/simulations/original")
        self.assertEqual(len(session.calls), 4)
        self.assertTrue(all(call == session.calls[0] for call in session.calls))
        self.assertEqual(getattr(caught.exception, "code", None), "CONNECTION_UNAVAILABLE")
        self.assertNotIn("private", str(caught.exception))
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 5, 15])

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_saved_location_get_recovers_without_post(self, sleep):
        expected = response(200)
        transport, session = self.transport([requests.ReadTimeout(), response(503), expected])
        self.assertIs(transport.request("GET", "/simulations/original"), expected)
        self.assertEqual([call[0] for call in session.calls], ["GET"] * 3)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_post_http_failure_is_not_retried(self, sleep):
        transport, session = self.transport([response(503), response()])
        with self.assertRaises(PlatformError):
            transport.request("POST", "/simulations")
        self.assertEqual(len(session.calls), 1)
        sleep.assert_not_called()

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    @patch("alpha_research.integrations.brain.runtime.transport.time.monotonic")
    def test_catalog_429_stops_retries_and_blocks_other_metadata_misses(self, clock, sleep):
        limited = response(429)
        limited.headers["Retry-After"] = "1"
        expected = response(200)
        clock.return_value = 100.0
        transport, session = self.transport([limited, expected, expected])
        with self.assertRaises(CatalogRateLimitError) as caught:
            transport.request("GET", "/data-sets")
        self.assertEqual(caught.exception.retry_after_seconds, 30)
        clock.return_value = 105.0
        with self.assertRaises(CatalogRateLimitError) as caught:
            transport.request("GET", "/data-fields")
        self.assertEqual(caught.exception.retry_after_seconds, 25)
        self.assertEqual(len(session.calls), 1)
        self.assertIs(transport.request("GET", "/simulations/original"), expected)
        clock.return_value = 130.0
        self.assertIs(transport.request("GET", "/data-fields"), expected)
        self.assertEqual(len(session.calls), 3)
        sleep.assert_not_called()

    @patch("alpha_research.integrations.brain.runtime.transport.time.monotonic", return_value=100.0)
    def test_catalog_429_respects_long_retry_after(self, clock):
        limited = response(429)
        limited.headers["Retry-After"] = "120"
        transport, session = self.transport([limited])
        with self.assertRaises(CatalogRateLimitError) as caught:
            transport.request("GET", "/operators")
        self.assertEqual(caught.exception.retry_after_seconds, 120)
        self.assertEqual(len(session.calls), 1)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_catalog_pagination_waits_one_second_only_between_serial_pages(self, sleep):
        for endpoint in ("/data-fields", "/data-sets"):
            with self.subTest(endpoint=endpoint):
                sleep.reset_mock()
                pages = []
                for start, size in ((0, 50), (50, 50), (100, 3)):
                    page = response(200)
                    page._content = json.dumps({
                        "count": 103,
                        "results": [{"id": str(i)} for i in range(start, start + size)],
                    }).encode()
                    pages.append(page)
                transport, session = self.transport(pages)
                events = []
                original_request = session.request

                def record_request(method, url, **kwargs):
                    events.append(("GET", kwargs["params"]["offset"]))
                    return original_request(method, url, **kwargs)

                session.request = record_request
                sleep.side_effect = lambda seconds: events.append(("sleep", seconds))
                result = transport.paginate(endpoint, {"region": "USA"})
                self.assertEqual(result, [{"id": str(i)} for i in range(103)])
                self.assertEqual(events, [("GET", 0), ("sleep", 1.0),
                                          ("GET", 50), ("sleep", 1.0), ("GET", 100)])
                self.assertEqual([call[2]["params"]["limit"] for call in session.calls], [50] * 3)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_catalog_single_page_or_invalid_page_does_not_sleep(self, sleep):
        for count, rows in ((1, [{"id": "one"}]), (0, []), (1, [])):
            with self.subTest(count=count, rows=rows):
                page = response(200)
                page._content = json.dumps({"count": count, "results": rows}).encode()
                transport, session = self.transport([page])
                if count and not rows:
                    with self.assertRaises(PlatformError):
                        transport.paginate("/data-fields", {})
                else:
                    self.assertEqual(transport.paginate("/data-fields", {}), rows)
                self.assertEqual(len(session.calls), 1)
                sleep.assert_not_called()

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_poll_failure_keeps_readback_classification(self,sleep):
        self.submit()
        with patch.object(self.client,"request",side_effect=requests.ReadTimeout()):
            with self.assertRaises(PlatformError):
                self.again()
        self.assertEqual(self.current()["attempt_status"],"SUBMITTED")

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_sustained_read_outage_survives_job_boundary(self,sleep):
        self.submit()
        self.reopen()
        with patch.object(self.client,"request",side_effect=requests.ConnectionError()):
            with self.assertRaises(PlatformError):
                self.again()
        self.assertEqual(self.current()["location"],"/simulations/one")
        self.assertEqual(len(self.posts),1)

    def test_collector_failure_code_survives_job_boundary(self):
        packet = self.submit()
        self.reopen()
        with patch.object(self.client, "request", side_effect=PlatformNetworkError("SIMULATION_READBACK_PENDING")):
            with self.assertRaises(PlatformNetworkError) as pending:
                self.again()
        self.assertEqual(pending.exception.recovery_code, "SIMULATION_READBACK_PENDING")
        self.assertEqual(self.current()["attempt_id"], packet["attempt_id"])
        self.assertEqual(self.current()["location"], packet["location"])
        self.assertEqual(self.current()["attempt_status"], "SUBMITTED")
        self.complete()
        self.reopen()
        self.assertEqual(self.again()["status"], "READ_BACK")
        self.assertEqual(len(self.posts), 1)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_stop_during_connection_backoff_prevents_another_post(self, sleep):
        transport, session = self.transport([requests.ConnectTimeout(), response()])
        stopped = [False]
        sleep.side_effect = lambda _: stopped.__setitem__(0, True)
        with self.assertRaises(PlatformNetworkError):
            transport.request("POST", "/simulations", retry_stop=lambda: stopped[0])
        self.assertEqual(len(session.calls), 1)
