"""BrainTransport owns its injected platform capabilities."""

import time
from threading import Condition
from alpha_research.integrations.brain.common import PlatformError


class BrainTransport:
    def __init__(self, client):
        self.client = client
        self._idle = Condition()
        self._active_calls = 0
        self._closing = False

    def request(self, method, path, **kwargs):
        with self._idle:
            if self._closing:
                raise PlatformError("account transport is closed")
            self._active_calls += 1
        try:
            return self._request(method, path, **kwargs)
        finally:
            with self._idle:
                self._active_calls -= 1
                self._idle.notify_all()

    def drain(self):
        with self._idle:
            self._closing = True
            while self._active_calls:
                self._idle.wait()

    def _request(self, method, path, **kwargs):
        for attempt in range(3):
            try:
                response = self.client.request(method, path, **kwargs)
            except PlatformError:
                raise
            except Exception as exc:
                raise PlatformError(
                    f"platform request failed: {type(exc).__name__}"
                ) from exc
            if not isinstance(getattr(response, "status_code", None), int):
                raise PlatformError("platform returned an unreadable HTTP response")
            if (
                response.status_code == 429
                and method in {"GET", "OPTIONS"}
                and attempt < 2
            ):
                try:
                    delay = max(
                        0.1, min(30.0, float(response.headers.get("Retry-After", 3)))
                    )
                except (TypeError, ValueError):
                    delay = 3.0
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
