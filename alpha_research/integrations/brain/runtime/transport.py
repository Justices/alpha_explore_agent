"""BrainTransport owns its injected platform capabilities."""

import time
from threading import Condition
import requests
from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError
from alpha_research.progress import write_progress
from alpha_research.observability import get_logger, failure_detail

logger = get_logger(__name__)


class BrainTransport:
    def __init__(self, client, *, retry_delays=(2, 5, 15)):
        self.client = client
        self.retry_delays = tuple(retry_delays)
        if any(type(delay) not in (int, float) or not 0 <= delay <= 30
               for delay in self.retry_delays) or len(self.retry_delays) > 3:
            raise ValueError("network retries require at most three bounded delays")
        self._idle = Condition()
        self._active_calls = 0
        self._closing = False

    def request(self, method, path, *, retry_stop=None, **kwargs):
        with self._idle:
            if self._closing:
                raise PlatformError("account transport is closed")
            self._active_calls += 1
        started = time.monotonic()
        safe_method = method if isinstance(method, str) and method in {"GET", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "HEAD"} else "OTHER"
        try:
            response = self._request(method, path, retry_stop=retry_stop, **kwargs)
            logger.debug("BRAIN HTTP %s status=%s elapsed_ms=%.1f", safe_method,
                         response.status_code, (time.monotonic() - started) * 1000)
            return response
        except Exception as exc:
            logger.warning("BRAIN HTTP %s failed elapsed_ms=%.1f error=%s", safe_method,
                           (time.monotonic() - started) * 1000, failure_detail(exc))
            raise
        finally:
            with self._idle:
                self._active_calls -= 1
                self._idle.notify_all()

    def drain(self):
        with self._idle:
            self._closing = True
            while self._active_calls:
                self._idle.wait()

    def _request(self, method, path, *, retry_stop=None, **kwargs):
        read_only = method in {"GET", "OPTIONS"}
        for attempt in range(len(self.retry_delays) + 1):
            try:
                response = self.client.request(method, path, **kwargs)
            except Exception as exc:
                cause = exc.__cause__ if isinstance(exc, PlatformError) else exc
                # Only the typed requests connect failure proves a write did
                # not reach HTTP submission. A generic Timeout/ConnectionError
                # never authorizes another POST.
                unconnected = isinstance(cause, requests.ConnectTimeout)
                transient_read = read_only and isinstance(
                    cause, (requests.Timeout, requests.ConnectionError)
                )
                if unconnected or transient_read:
                    code = "CONNECTION_UNAVAILABLE" if unconnected else "NETWORK_READ_UNAVAILABLE"
                    if attempt == len(self.retry_delays) or (retry_stop and retry_stop()):
                        raise PlatformNetworkError(code) from cause
                    delay = self.retry_delays[attempt]
                    logger.warning("BRAIN 网络重试 reason=%s attempt=%s delay_s=%s", code, attempt + 1, delay)
                    write_progress(f"{'连接超时' if unconnected else '平台查询超时或断线'}，{delay} 秒后重试 · {attempt + 1}/{len(self.retry_delays)}")
                    time.sleep(delay)
                    if retry_stop and retry_stop():
                        raise PlatformNetworkError(code) from cause
                    continue
                if isinstance(exc, PlatformError):
                    raise
                raise PlatformError(
                    f"platform request failed: {type(exc).__name__}"
                ) from exc
            if not isinstance(getattr(response, "status_code", None), int):
                raise PlatformError("platform returned an unreadable HTTP response")
            if (
                response.status_code in {429, 502, 503, 504}
                and read_only
            ):
                if attempt == len(self.retry_delays):
                    raise PlatformNetworkError("NETWORK_READ_UNAVAILABLE")
                try:
                    delay = max(
                        0.1, min(30.0, float(response.headers.get("Retry-After", self.retry_delays[attempt])))
                    )
                except (TypeError, ValueError):
                    delay = self.retry_delays[attempt]
                logger.warning("BRAIN HTTP 重试 status=%s attempt=%s delay_s=%s",
                               response.status_code, attempt + 1, delay)
                time.sleep(delay)
                continue
            if not 200 <= response.status_code < 300:
                raise PlatformError(
                    f"platform request returned HTTP {response.status_code}"
                )
            return response

    @staticmethod
    def json(response):
        try:
            return response.json()
        except (ValueError, TypeError) as exc:
            raise PlatformError("platform response is not readable JSON") from exc

    def paginate(self, path, params):
        rows, offset, total, identifiers = [], 0, None, set()
        while offset <= 100000:
            page = self.json(
                self.request(
                    "GET", path, params={**params, "limit": 50, "offset": offset}
                )
            )
            if not isinstance(page, dict) or not isinstance(page.get("results"), list):
                raise PlatformError("platform catalog page is unreadable")
            count = page.get("count")
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                raise PlatformError("platform catalog count is unavailable")
            if total is None:
                total = count
            if count != total:
                raise PlatformError("platform catalog changed during pagination")
            current = page["results"]
            if not current and offset < total:
                raise PlatformError("platform catalog is incomplete")
            if any(
                not isinstance(row, dict)
                or not isinstance(row.get("id"), str)
                or not row["id"]
                for row in current
            ):
                raise PlatformError("platform catalog contains invalid records")
            page_ids = {row["id"] for row in current}
            if len(page_ids) != len(current) or page_ids.intersection(identifiers):
                raise PlatformError("platform catalog contains duplicate records")
            identifiers.update(page_ids)
            rows.extend(current)
            offset += len(current)
            if offset == total:
                return rows
            if offset > total:
                raise PlatformError("platform catalog contains too many rows")
        raise PlatformError("platform catalog exceeds pagination limit")
