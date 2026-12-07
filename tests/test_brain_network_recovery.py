"""Network retries must distinguish an unconnected POST from a lost response."""

import unittest
from unittest.mock import patch

import requests

from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.transport import BrainTransport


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


if __name__ == "__main__":
    unittest.main()
