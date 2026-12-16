"""Network retries must distinguish an unconnected POST from a lost response."""

import json
import unittest
from unittest.mock import patch

import requests
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.transport import BrainTransport
from alpha_research.integrations.brain.common import PlatformNetworkError
from alpha_research.domain.platform_failures import CatalogRateLimitError
from alpha_research.integrations.brain.runtime.collector import SimulationCollector
from alpha_research.integrations.brain.runtime.jobs import SimulationJobs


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


class NetworkRecoveryTests(unittest.TestCase):
    def transport(self, outcomes):
        session = Session(outcomes)
        client = BrainHttpClient(session=session)
        client.authenticated = True
        return BrainTransport(client), session

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_connection_timeout_retries_identical_post(self, sleep):
        expected = response()
        transport, session = self.transport([requests.ConnectTimeout("private"), expected])
        result = transport.request("POST", "/simulations", json={"regular": "rank(a)"})
        self.assertIs(result, expected)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(session.calls[0], session.calls[1])
        sleep.assert_called_once_with(2)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_post_read_timeout_is_not_retried(self, sleep):
        transport, session = self.transport([requests.ReadTimeout("private"), response()])
        with self.assertRaises(PlatformError):
            transport.request("POST", "/simulations", json={"regular": "rank(a)"})
        self.assertEqual(len(session.calls), 1)
        sleep.assert_not_called()

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_connection_retries_stop_on_ambiguous_post_failure(self, sleep):
        transport, session = self.transport([
            requests.ConnectTimeout(), requests.ReadTimeout(), response(),
        ])
        with self.assertRaises(PlatformError) as caught:
            transport.request("POST", "/simulations")
        self.assertIsInstance(caught.exception.__cause__, requests.ReadTimeout)
        self.assertEqual(len(session.calls), 2)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_exhausted_connection_retries_have_explicit_unsubmitted_code(self, sleep):
        transport, session = self.transport([requests.ConnectTimeout("private")] * 4)
        with self.assertRaises(PlatformError) as caught:
            transport.request("POST", "/simulations")
        self.assertEqual(len(session.calls), 4)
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

    def test_poll_failure_keeps_readback_classification(self):
        transport = Mock()
        transport.request.side_effect = PlatformNetworkError("CONNECTION_UNAVAILABLE")
        collector = SimulationCollector(transport=transport, workspace=Mock(), tags=Mock(),
                                        history=Mock(), poll_timeout=10)
        with self.assertRaises(PlatformError) as caught:
            collector.poll("/simulations/original")
        self.assertEqual(getattr(caught.exception, "code", None), "SIMULATION_READBACK_PENDING")
        self.assertEqual(getattr(caught.exception, "recovery_code", None), "CONNECTION_UNAVAILABLE")
        transport.request.assert_called_once_with("GET", "/simulations/original")

    def test_sustained_read_outage_survives_job_boundary(self):
        transport = Mock()
        transport.request.side_effect = PlatformNetworkError("NETWORK_READ_UNAVAILABLE")
        collector = SimulationCollector(transport=transport, workspace=Mock(), tags=Mock(),
                                        history=Mock(), poll_timeout=10)
        request = {"case_key": "case", "run_id": "run", "batch_id": "batch", "label": "production"}
        with ThreadPoolExecutor(max_workers=1) as executor:
            jobs = SimulationJobs(executor, 1)
            job = jobs.enqueue(collector, request, {}, {"resume_url": "/simulations/original"})
            receipt = jobs.collect({"job_ids": [job["job_id"]], "wait_seconds": 1})
        self.assertEqual(receipt.get("error_code"), "NETWORK_READ_UNAVAILABLE")

    def test_collector_failure_code_survives_job_boundary(self):
        collector = Mock()
        collector.finish.side_effect = PlatformNetworkError("SIMULATION_READBACK_PENDING")
        collector.workspace.metadata.return_value = {}
        with ThreadPoolExecutor(max_workers=1) as executor:
            jobs = SimulationJobs(executor, 1)
            job = jobs.enqueue(collector, {"case_key": "case", "run_id": "run", "batch_id": "batch", "label": "production"}, {}, {})
            receipt = jobs.collect({"job_ids": [job["job_id"]], "wait_seconds": 1})
        self.assertEqual(receipt.get("error_code"), "SIMULATION_READBACK_PENDING")

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_stop_during_connection_backoff_prevents_another_post(self, sleep):
        transport, session = self.transport([requests.ConnectTimeout(), response()])
        stopped = [False]
        sleep.side_effect = lambda _: stopped.__setitem__(0, True)
        with self.assertRaises(PlatformNetworkError):
            transport.request("POST", "/simulations", retry_stop=lambda: stopped[0])
        self.assertEqual(len(session.calls), 1)


if __name__ == "__main__":
    unittest.main()
