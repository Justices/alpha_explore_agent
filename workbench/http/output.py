"""Serialize a single socket response and log only known routes and delivery outcomes."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
import json
from time import monotonic

from alpha_research.observability import failure_detail, get_logger
from workbench.application.database_views import TASK_VIEW_ROUTE

logger = get_logger("workbench.http.handler")
_POLL_ROUTES = {"/api/status", "/api/tasks", "/api/launch", "/api/launches", "/api/slots"}
_KNOWN_ROUTES = _POLL_ROUTES | {"/", "/api/database", "/api/database/export", "/api/database/delete", "/api/runtime-history", "/api/simulation-results", "/api/prestudy-results", "/api/alpha-results", "/api/record-page", "/api/campaigns", "/api/campaign-detail", "/api/credentials", "/api/research", "/api/plan", "/api/workbench-records", "/api/catalog/pull", "/api/catalog/settings", "/api/catalog/datasets", "/api/catalog/fields", "/api/evaluations", "/api/models", "/api/research-summary", "/api/data-profiles", "/api/data-profiles/structure", "/api/data-profiles/members", "/api/data-profiles/graph", "/api/intelligence/history", "/api/intelligence/feedback", "/api/intelligence/tasks", "/api/data-intelligence/taxonomy", "/api/data-intelligence/category-taxonomy", "/api/data-intelligence/refresh-taxonomy", "/api/research-intelligence/directions", "/api/research-intelligence/assets", "/api/field-prestudy", "/api/queue-action"}


LOGIN_ROUTES = {"/api/credentials/login", "/api/credentials/forget"}


def log_route(path):
    route = str(path).split("?", 1)[0]
    if route in _KNOWN_ROUTES or route in LOGIN_ROUTES or route == "/api/intelligence/profile-plans":
        return route
    if TASK_VIEW_ROUTE.fullmatch(route):
        return route
    return "<unknown>"


class WorkbenchOutput(BaseHTTPRequestHandler):
    def handle_one_request(self):
        self._request_started = monotonic()
        return super().handle_one_request()

    @contextmanager
    def _response_output(self, code):
        """Keep socket write failures out of application error and retry paths."""
        status = int(code)
        route = log_route(getattr(self, "path", ""))
        method = getattr(self, "command", "")
        method = method if method in {"GET", "POST", "HEAD", "OPTIONS"} else "OTHER"
        try:
            yield
        except OSError as exc:
            self.close_connection = True
            elapsed = (monotonic() - self._request_started) * 1000
            if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
                log = logger.warning if method == "POST" else logger.debug
                outcome = "响应连接已断开"
            else:
                log = logger.error
                outcome = "响应写入失败"
            log("HTTP %s method=%s route=%s intended_code=%s elapsed_ms=%.1f error=%s",
                outcome, method, route, status, elapsed, failure_detail(exc))
            return
        elapsed = (monotonic() - self._request_started) * 1000
        log = (logger.error if status >= 500 else logger.warning if status >= 400
               else logger.debug if method == "GET" and (route in _POLL_ROUTES or route.startswith("/api/tasks/"))
               else logger.info)
        log("HTTP %s %s status=%s elapsed_ms=%.1f", method, route, status, elapsed)

    def log_message(self, format, *args):
        # send_response logs before any bytes are sent and includes the raw URL.
        # Only _response_output records the delivery outcome.
        pass

    def log_error(self, format, *args):
        logger.debug("HTTP 协议错误 route=%s", log_route(getattr(self, "path", "")))

    def send_error(self, code, message=None, explain=None):
        with self._response_output(code):
            super().send_error(code, message, explain)

    def respond(self, code, content_type, body, cookie=None, etag=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        if etag:
            self.send_header("ETag", etag)
            if self.path == "/api/workbench-records":
                self.send_header("X-Records-Source", "postgresql")
                self.send_header("X-Records-Scope", "project")
        with self._response_output(code):
            self.end_headers()
            self.wfile.write(body)

    def respond_json(self, code, payload, cookie=None, etag=None):
        self.respond(
            code,
            "application/json; charset=utf-8",
            json.dumps(payload, ensure_ascii=False, default=str, allow_nan=False).encode("utf-8"),
            cookie,
            etag,
        )
