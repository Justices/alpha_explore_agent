"""PF-HTTP-01. Exercise requests' real prepare/send/cookie handling without a network."""

from concurrent.futures import Future, ThreadPoolExecutor
from email.message import Message
from threading import Barrier, Condition, Event, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import requests

from alpha_research.domain.platform_failures import CatalogRateLimitError, PlatformError
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.runtime.transport import BrainTransport


def response(status=200, *cookies):
    headers = Message()
    for cookie in cookies:
        headers.add_header("Set-Cookie", cookie)
    result = requests.Response()
    result.status_code = status
    result.raw = SimpleNamespace(_original_response=SimpleNamespace(msg=headers))
    result._content = b"{}"
    return result


class OfflineAdapter(requests.adapters.BaseAdapter):
    def __init__(self):
        self.lock = Lock()
        self.login_count = self.close_count = 0
        self.calls = []
        self.login = lambda number: response(201, f"sid={number}; Path=/")
        self.handle = lambda request: response()

    def send(self, request, **kwargs):
        with self.lock:
            if self.close_count:
                raise AssertionError("send after pool close")
            login = request.path_url == "/authentication"
            if login:
                self.login_count += 1
                number = self.login_count
            else:
                self.calls.append((request.method, request.path_url))
        result = self.login(number) if login else self.handle(request)
        result.request = request
        result.url = request.url
        return result

    def close(self):
        self.close_count += 1


class BrainSessionConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.session = requests.Session()
        self.session.trust_env = False
        self.adapter = OfflineAdapter()
        self.session.mount("https://", self.adapter)
        self.credentials = {"username": "offline", "password": "fixture"}
        self.draining = Event()
        state = Condition()
        original_wait = state.wait_for

        def observe_drain(predicate, timeout=None):
            self.draining.set()
            return original_wait(predicate, timeout)

        state.wait_for = observe_drain
        with patch("alpha_research.integrations.brain.client.Condition", return_value=state):
            self.client = BrainHttpClient(self.session, credentials=self.credentials)
        self.transport = BrainTransport(self.client, retry_delays=())
        self.addCleanup(self.client.close)
        self.pool = ThreadPoolExecutor(max_workers=8)
        self.addCleanup(self.pool.shutdown)

    def block_send(self):
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def block():
            entered.set()
            self.assertTrue(release.wait(10), "send was not released")

        return entered, release, block

    def test_independent_reads_reach_the_same_adapter_before_any_returns(self):
        calls = [
            ("GET", "/alphas/A/correlations/self"), ("GET", "/simulations/one"),
            ("OPTIONS", "/simulations"), ("GET", "/alphas/B"),
            ("GET", "/operators"), ("GET", "/data-fields"), ("GET", "/data-sets"),
            ("GET", "/simulations/two"),
        ]
        reached = Barrier(len(calls), timeout=5)

        def read(request):
            self.assertEqual(request.headers.get("Cookie"), "sid=1")
            reached.wait()
            return response()

        self.adapter.handle = read
        jobs = [self.pool.submit(self.transport.request, *call) for call in calls]
        self.assertEqual([job.result(8).status_code for job in jobs], [200] * len(calls))
        self.assertEqual(self.adapter.login_count, 1)
        self.assertCountEqual(self.adapter.calls, calls)

    def test_concurrent_401s_share_refresh_and_late_writes_never_replay(self):
        reads = [("GET", "/alphas/A"), ("OPTIONS", "/simulations"), ("GET", "/simulations/one")]
        writes = [("POST", "/simulations"), ("PATCH", "/alphas/B")]
        reached = Barrier(len(reads + writes), timeout=5)
        _, release, block = self.block_send()

        def handle(request):
            if request.headers.get("Cookie") == "sid=1":
                reached.wait()
                if request.method in {"POST", "PATCH"}:
                    block()
                return response(401, "sid=; Path=/; Max-Age=0")
            self.assertEqual(request.headers.get("Cookie"), "sid=2")
            return response()

        self.adapter.handle = handle
        jobs = [self.pool.submit(self.client.request, *call) for call in reads + writes]
        for job in jobs[:len(reads)]:
            self.assertEqual(job.result(8).status_code, 200)
        release.set()
        for job in jobs[len(reads):]:
            self.assertEqual(job.result(5).status_code, 401)
        self.assertTrue(self.client.authenticated)
        self.assertEqual(self.session.cookies.get_dict(), {"sid": "2"})
        self.assertEqual(self.adapter.login_count, 2)
        self.assertCountEqual(self.adapter.calls, reads * 2 + writes)

    def test_second_401_invalidates_without_a_third_attempt(self):
        self.adapter.handle = lambda request: response(401, "sid=; Path=/; Max-Age=0")
        self.assertEqual(self.client.request("OPTIONS", "/simulations").status_code, 401)
        self.assertEqual(self.adapter.login_count, 2)
        self.assertEqual(len(self.adapter.calls), 2)
        self.assertFalse(self.client.authenticated)
        self.assertFalse(self.session.cookies)

    def test_parallel_cookie_changes_merge_by_key_and_preserve_deletions(self):
        entered, release, block = self.block_send()
        self.adapter.login = lambda n: response(
            201, "sid=1; Path=/", "obsolete=1; Path=/", "obsolete=2; Path=/alphas")

        def handle(request):
            if request.path_url == "/alphas/slow":
                block()
                return response(200, "slow=ok; Path=/", "sid=stale; Path=/")
            return response(200, "fast=ok; Path=/", "sid=2; Path=/",
                            "obsolete=; Max-Age=0; Path=/")

        self.adapter.handle = handle
        slow = self.pool.submit(self.client.request, "GET", "/alphas/slow")
        self.assertTrue(entered.wait(5))
        fast = self.pool.submit(self.client.request, "GET", "/simulations/fast")
        self.assertEqual(fast.result(5).status_code, 200)
        self.assertFalse(slow.done())
        release.set()
        self.assertEqual(slow.result(5).status_code, 200)
        self.assertEqual({(c.path, c.name): c.value for c in self.session.cookies}, {
            ("/", "sid"): "2", ("/", "slow"): "ok", ("/", "fast"): "ok",
            ("/alphas", "obsolete"): "2",
        })

    def test_password_change_discards_old_inflight_cookie_writes(self):
        entered, release, block = self.block_send()

        def handle(request):
            if request.path_url == "/alphas/slow":
                block()
                return response(200, "sid=old; Path=/", "old_only=1; Path=/")
            self.assertEqual(request.headers.get("Cookie"), "sid=2")
            return response()

        self.adapter.handle = handle
        slow = self.pool.submit(self.client.request, "GET", "/alphas/slow")
        self.assertTrue(entered.wait(5))
        with self.assertRaises(ValueError):
            self.client.replace_credentials(dict(self.credentials, username="other"))
        new = dict(self.credentials, password="replacement")
        self.client.replace_credentials(new)
        self.assertFalse(self.session.cookies)
        self.client.request("GET", "/simulations/fast")
        release.set()
        self.assertEqual(slow.result(5).status_code, 200)
        self.client.replace_credentials(new)
        self.client.request("GET", "/alphas/after")
        self.assertEqual(self.session.cookies.get_dict(), {"sid": "2"})
        self.assertEqual(self.adapter.login_count, 2)

    def test_password_change_during_authentication_discards_old_login(self):
        entered, release, block = self.block_send()

        def login(number):
            if number == 1:
                block()
                return response(201, "old_only=1; Path=/")
            return response(201, "new_only=1; Path=/")

        self.adapter.login = login
        job = self.pool.submit(self.client.request, "POST", "/simulations")
        self.assertTrue(entered.wait(5))
        self.client.replace_credentials(dict(self.credentials, password="replacement"))
        release.set()
        self.assertEqual(job.result(5).status_code, 200)
        self.assertEqual(self.session.cookies.get_dict(), {"new_only": "1"})
        self.assertEqual(self.adapter.login_count, 2)
        self.assertEqual(self.adapter.calls, [("POST", "/simulations")])

    def test_failed_login_wakes_waiters_and_next_call_can_log_in(self):
        entered, release, block = self.block_send()
        waiting = Event()

        class ObservedLogin(Future):
            def result(self, timeout=None):
                if not self.done():
                    waiting.set()
                return super().result(timeout)

        def login(number):
            if number == 1:
                block()
                return response(403, "invalid=1; Path=/")
            return response(201, "sid=2; Path=/")

        self.adapter.login = login
        with patch("alpha_research.integrations.brain.client.Future", ObservedLogin):
            first = self.pool.submit(self.client.request, "GET", "/alphas/first")
            self.assertTrue(entered.wait(5))
            second = self.pool.submit(self.client.request, "GET", "/alphas/second")
            self.assertTrue(waiting.wait(5))
            release.set()
            for job in (first, second):
                with self.assertRaisesRegex(PlatformError, "authentication failed: HTTP 403"):
                    job.result(5)
        self.assertEqual(self.adapter.calls, [])
        self.assertFalse(self.session.cookies)
        self.client.request("GET", "/alphas/next")
        self.assertEqual(self.adapter.login_count, 2)

    def test_close_rejects_new_calls_and_drains_even_when_inflight_send_fails(self):
        entered, release, block = self.block_send()

        def handle(request):
            block()
            raise requests.ReadTimeout("offline")

        self.adapter.handle = handle
        job = self.pool.submit(self.client.request, "GET", "/simulations/one")
        self.assertTrue(entered.wait(5))
        closing = self.pool.submit(self.client.close)
        self.assertTrue(self.draining.wait(5))
        self.assertFalse(closing.done())
        self.assertEqual(self.adapter.close_count, 0)
        with self.assertRaisesRegex(PlatformError, "closed"):
            self.client.request("GET", "/alphas/new")
        release.set()
        with self.assertRaisesRegex(PlatformError, "ReadTimeout"):
            job.result(5)
        closing.result(5)
        self.client.close()
        self.assertEqual(self.adapter.close_count, 1)

    @patch("alpha_research.integrations.brain.runtime.transport.time.monotonic", return_value=100)
    def test_overlapping_catalog_429s_keep_the_longest_account_cooldown(self, clock):
        entered, release, block = self.block_send()

        def handle(request):
            if request.path_url == "/simulations/one":
                return response()
            limited = response(429)
            if request.path_url == "/data-sets":
                block()
                limited.headers["Retry-After"] = "30"
            else:
                limited.headers["Retry-After"] = "120"
            return limited

        self.adapter.handle = handle
        slow = self.pool.submit(self.transport.request, "GET", "/data-sets")
        self.assertTrue(entered.wait(5))
        with self.assertRaises(CatalogRateLimitError):
            self.transport.request("GET", "/operators")
        clock.return_value = 110
        release.set()
        with self.assertRaises(CatalogRateLimitError) as caught:
            slow.result(5)
        self.assertEqual(caught.exception.retry_after_seconds, 110)
        with self.assertRaises(CatalogRateLimitError) as caught:
            self.transport.request("GET", "/data-fields")
        self.assertEqual(caught.exception.retry_after_seconds, 110)
        self.assertEqual(self.transport.request("GET", "/simulations/one").status_code, 200)
        self.assertEqual(len(self.adapter.calls), 3)
