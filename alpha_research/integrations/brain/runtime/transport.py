"""BrainTransport owns its injected platform capabilities."""

import math
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from threading import Condition, Lock
import requests
from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError
from alpha_research.domain.platform_failures import CatalogRateLimitError
from alpha_research.progress import write_progress
from alpha_research.observability import get_logger, failure_detail
from alpha_research.integrations.brain.runtime.observations import (
    endpoint_kind as _endpoint_kind, observe_request, record_observation,
)

logger = get_logger(__name__)
_CATALOG_ENDPOINTS = frozenset({"DATASETS", "DATA_FIELDS", "OPERATORS", "THEMES"})
_CATALOG_COOLDOWN_SECONDS = 30
_CATALOG_PAGE_INTERVAL_SECONDS = 1.0


def _catalog_retry_after(response):
    """Respect delta-seconds or HTTP-date; avoid tight loops on short 429s."""
    raw = response.headers.get("Retry-After")
    try:
        seconds = float(raw)
    except (TypeError, ValueError, OverflowError):
        try:
            date = parsedate_to_datetime(raw)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = (date - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError, AttributeError):
            seconds = 0
    if not math.isfinite(seconds):
        seconds = 0
    return max(_CATALOG_COOLDOWN_SECONDS, math.ceil(seconds))



def _json_failure_metadata(response):
    """Derive bounded diagnostic facts without exposing body or headers."""
    status = getattr(response, "status_code", None)
    status = status if type(status) is int and 100 <= status <= 599 else None
    headers = getattr(response, "headers", {})
    content_type = headers.get("Content-Type", "") if hasattr(headers, "get") else ""
    media = content_type.partition(";")[0].strip().lower() if isinstance(content_type, str) else ""
    media_kind = ("JSON" if media == "application/json" or media.endswith("+json")
                  else "HTML" if media in ("text/html", "application/xhtml+xml")
                  else "TEXT" if media.startswith("text/") else "OTHER" if media else "ABSENT")
    content = getattr(response, "content", None)
    size = len(content) if isinstance(content, bytes) else None
    prefix = content[:256].lstrip().lower() if isinstance(content, bytes) else b""
    html = prefix.startswith((b"<!doctype html", b"<html", b"<head", b"<body"))
    reason = ("EMPTY_RESPONSE" if size == 0 else "HTML_RESPONSE"
              if html or media_kind == "HTML" else "INVALID_JSON")
    request = getattr(response, "request", None)
    method = getattr(request, "method", None)
    method = method if isinstance(method, str) and method in {"GET", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "HEAD"} else "UNKNOWN"
    url = getattr(request, "url", None) or getattr(response, "url", None)
    retry_after = bool(headers.get("Retry-After")) if hasattr(headers, "get") else False
    return method, _endpoint_kind(url), status, media_kind, size, reason, retry_after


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
        self._catalog_lock = Lock()
        self._catalog_blocked_until = 0.0

    @property
    def origin(self):
        return self.client.base_url

    def request(self, method, path, *, retry_stop=None, **kwargs):
        with self._idle:
            if self._closing:
                raise PlatformError("account transport is closed")
            self._active_calls += 1
        started = time.monotonic()
        safe_method = method if isinstance(method, str) and method in {"GET", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "HEAD"} else "OTHER"
        endpoint = _endpoint_kind(path)
        try:
            response = observe_request("transport_operation", method, path, self._request,
                                       method, path, retry_stop=retry_stop, **kwargs)
            logger.debug("BRAIN HTTP %s endpoint=%s status=%s elapsed_ms=%.1f", safe_method,
                         endpoint, response.status_code, (time.monotonic() - started) * 1000)
            return response
        except Exception as exc:
            logger.warning("BRAIN HTTP %s failed endpoint=%s elapsed_ms=%.1f error=%s", safe_method,
                           endpoint, (time.monotonic() - started) * 1000, failure_detail(exc))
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

    def _catalog_attempt(self, method, path, kwargs):
        # The account transport owns cooldown across metadata partitions.
        # A 429 returns immediately instead of sleeping under a snapshot lease.
        # Cached reads, simulation polling, and writes use their existing paths.
        with self._catalog_lock:
            remaining = self._catalog_blocked_until - time.monotonic()
            if remaining > 0:
                raise CatalogRateLimitError(math.ceil(remaining))
        response = observe_request("transport_attempt", method, path,
                                   self.client.request, method, path, **kwargs)
        if getattr(response, "status_code", None) == 429:
            delay = _catalog_retry_after(response)
            with self._catalog_lock:
                now = time.monotonic()
                # Concurrent 429s may extend but never shorten the cooldown.
                self._catalog_blocked_until = max(self._catalog_blocked_until, now + delay)
                remaining = math.ceil(self._catalog_blocked_until - now)
            logger.warning("BRAIN 目录限流 endpoint=%s cooldown_s=%s",
                           _endpoint_kind(path), remaining)
            raise CatalogRateLimitError(remaining)
        return response

    def _request(self, method, path, *, retry_stop=None, **kwargs):
        read_only = method in {"GET", "OPTIONS"}
        for attempt in range(len(self.retry_delays) + 1):
            try:
                if method == "GET" and _endpoint_kind(path) in _CATALOG_ENDPOINTS:
                    response = self._catalog_attempt(method, path, kwargs)
                else:
                    response = observe_request("transport_attempt", method, path,
                                               lambda: self.client.request(method, path, **kwargs))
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
                    started_wait = time.monotonic()
                    time.sleep(delay)
                    record_observation("retry_wait", method, path, (time.monotonic() - started_wait) * 1000)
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
                started_wait = time.monotonic()
                time.sleep(delay)
                record_observation("retry_wait", method, path, (time.monotonic() - started_wait) * 1000)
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
            method, endpoint, status, media, size, reason, retry_after = _json_failure_metadata(response)
            # An empty pending simulation poll can be normal. The collector
            # remains responsible for interpreting status and Retry-After.
            pending = (endpoint == "SIMULATION_STATUS" and reason == "EMPTY_RESPONSE"
                       and (status in (202, 204) or retry_after))
            log = logger.debug if pending else logger.warning
            position = getattr(exc, "pos", None)
            log("BRAIN JSON decode failed method=%s endpoint=%s status=%s media=%s "
                "body_bytes=%s reason=%s retry_after_present=%s json_position=%s",
                method, endpoint, status, media, size, reason, retry_after,
                position if type(position) is int else None)
            raise PlatformError("platform response is not readable JSON") from exc

    def paginate(self, path, params):
        rows, offset, total, identifiers = [], 0, None, set()
        while offset <= 100000:
            page = self.json(
                self.request(
                    "GET", path, params={**params, "limit": 50, "offset": offset}
                )
            )
            if (not isinstance(page, dict) or not isinstance(page.get("results"), list)
                    or page.get("error") or page.get("partial") is True):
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
                if page.get("next") or page.get("complete") is False:
                    raise PlatformError("platform catalog is incomplete")
                return rows
            if offset > total:
                raise PlatformError("platform catalog contains too many rows")
            # A complete page must be validated before the next serial GET.
            # Delay only between remote catalog pages, never after the final
            # page, on a cache hit, or during simulation polling.
            if offset <= 100000 and _endpoint_kind(path) in _CATALOG_ENDPOINTS:
                time.sleep(_CATALOG_PAGE_INTERVAL_SECONDS)
        raise PlatformError("platform catalog exceeds pagination limit")
