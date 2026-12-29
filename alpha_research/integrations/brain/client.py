"""The sole authenticated HTTP session for a BRAIN account."""

import json
import os
import time
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Condition
from urllib.parse import urljoin, urlsplit

import requests

from alpha_research.state.paths import expand_path
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.session_view import RequestSessionView
from alpha_research.integrations.brain.runtime.observations import (
    observe_request, record_observation,
)


class AuthenticationError(PlatformError):
    """HTTP status only. The authentication body can contain sensitive details."""

    def __init__(self, status):
        self.status = status
        super().__init__(f"BRAIN authentication failed: HTTP {status}")


@dataclass(frozen=True)
class VerifiedSession:
    subject: str
    generation: int
    session: RequestSessionView = field(repr=False)


class BrainHttpClient:
    """One in-memory session using injected credentials or the selected file."""

    base_url = "https://api.worldquantbrain.com"

    def __init__(self, session=None, *, credentials=None):
        self._credentials = None
        self._account = None
        self._verified_subject = None
        self._verified_generation = None
        if credentials is not None:
            if not isinstance(credentials, dict) or not all(
                isinstance(credentials.get(key), str) and credentials[key].strip()
                for key in ("username", "password")
            ):
                raise PlatformError("BRAIN credentials input is invalid")
            self._credentials = credentials["username"], credentials["password"]
        self.session = session or requests.Session()
        self._state = Condition()
        self._inflight = 0
        self._closing = False
        self._closed = False
        self._generation = 0
        self._login_pending = None
        self.authenticated = False

    def _url(self, path):
        url = urljoin(self.base_url + "/", path)
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.hostname != "api.worldquantbrain.com"
            or parts.port not in (None, 443)
            or parts.username
            or parts.password
        ):
            raise PlatformError("platform URL has an unexpected origin")
        return url

    def replace_credentials(self, credentials):
        """Refresh an in-memory password without changing the account identity."""
        if (
            not isinstance(credentials, dict)
            or set(credentials) != {"username", "password"}
            or not all(
                isinstance(value, str) and value.strip()
                for value in credentials.values()
            )
        ):
            raise PlatformError("BRAIN credentials input is invalid")
        replacement = credentials["username"], credentials["password"]
        with self._state:
            if self._closing or replacement[0] != self.catalog_account:
                raise ValueError("当前工作区已绑定另一个 BRAIN 账号")
            self._update_credentials(replacement)

    def renew_login(self, verified):
        """Accept a changed login name only from an independently verified session."""
        with verified._state:
            subject, replacement = verified._verified_subject, verified._credentials
        with self._state:
            if self._closing or not subject or subject != self._verified_subject or not replacement:
                raise ValueError("无法确认相同的 BRAIN 登录身份")
            self._update_credentials(replacement)

    def _update_credentials(self, replacement):
        if replacement != self._credentials:
            self._account = replacement[0]
            self._credentials = replacement
            self._invalidate()
            cookies = getattr(self.session, "cookies", None)
            if cookies is not None:
                cookies.clear()

    def _invalidate(self):
        self._generation += 1
        self.authenticated = False

    @classmethod
    def configured_account(cls):
        """Resolve the configured account without creating a transport session."""
        return cls._file_credentials()[0]

    @classmethod
    def configured_credentials(cls):
        """Read the selected file for explicit import into the user's system vault."""
        username, password = cls._file_credentials()
        return {"username": username, "password": password}

    @staticmethod
    def _file_credentials():
        source = os.environ.get("BRAIN_CREDENTIALS_FILE")
        if not source:
            raise PlatformError("BRAIN_CREDENTIALS_FILE is not configured")
        try:
            data = json.loads(expand_path(source).read_text(encoding="utf-8-sig"))
            nested = data.get("credentials") or {}
            if not isinstance(nested, dict):
                raise ValueError("invalid credentials object")
            email = nested.get("email") or data.get("email")
            password = nested.get("password") or data.get("password")
            if (
                not isinstance(email, str)
                or not email
                or not isinstance(password, str)
                or not password
            ):
                raise ValueError("incomplete credentials")
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            raise PlatformError(
                "BRAIN credentials file is unavailable or invalid"
            ) from exc
        return email, password

    def _auth(self):
        auth = self._credentials or self._file_credentials()
        if self._account is not None and self._account != auth[0]:
            raise PlatformError("BRAIN account changed during the platform session")
        self._account = auth[0]
        return auth

    def _login(self, http, auth):
        try:
            response = observe_request(
                "http_request", "POST", "/authentication", http.post,
                self.base_url + "/authentication",
                auth=auth,
                timeout=40,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise PlatformError(
                f"BRAIN authentication failed: {type(exc).__name__}"
            ) from exc
        if response.status_code not in (200, 201):
            raise AuthenticationError(response.status_code)

    def verify_login(self):
        with self._state:
            generation = self._generation
        response = self.request("GET", "/authentication")
        with self._state:
            if generation != self._generation:
                generation = self._generation
                retry = True
            else:
                retry = False
        if retry:
            response = self.request("GET", "/authentication")
        if response.status_code != 200:
            raise AuthenticationError(response.status_code)
        try:
            document = response.json()
        except ValueError:
            raise PlatformError("BRAIN authentication response is unreadable") from None
        user = document.get("user") if isinstance(document, dict) else None
        subject = user.get("id") if isinstance(user, dict) else None
        if not isinstance(subject, str) or not subject.strip() or subject != subject.strip():
            raise PlatformError("BRAIN authentication identity unavailable")
        with self._state:
            if generation != self._generation or self._closing:
                raise PlatformError("BRAIN login was superseded")
            if self._verified_subject is not None and self._verified_subject != subject:
                raise PlatformError("BRAIN authentication identity changed")
            self._verified_subject = subject
            self._verified_generation = generation
        return subject

    @contextmanager
    def verified_session(self, *, login):
        """Authenticate before an attempt. Observation can only borrow an existing login."""
        with self._state:
            if self._closing:
                raise PlatformError("platform session is closed")
            self._inflight += 1
        try:
            if login:
                self.verify_login()
            with self._state:
                if (not self.authenticated or not self._verified_subject or self._closing
                        or self._generation != self._verified_generation):
                    raise PlatformError("BRAIN login required")
                ticket = VerifiedSession(self._verified_subject, self._generation, RequestSessionView(self.session))
            yield ticket
        finally:
            with self._state:
                self._inflight -= 1
                self._state.notify_all()

    def require_session(self, ticket):
        with self._state:
            if (self._closing or not self.authenticated or ticket.generation != self._generation
                    or self._verified_subject != ticket.subject or self._verified_generation != ticket.generation):
                raise PlatformError("BRAIN login expired")

    def verified_request(self, ticket, method, path, *, delivery_closed=None, **params):
        """One call with the original authentication view. No re-login or redirects."""
        url = self._url(path)
        with self._state:
            self.require_session(ticket)
            if method in {"POST", "PATCH"} and (delivery_closed is None or delivery_closed()):
                raise PlatformError("Delivery revoked")
        response = observe_request("http_request", method, path, ticket.session.http.request,
                                   method, url, timeout=40, allow_redirects=False, **params)
        with self._state:
            if ticket.generation == self._generation:
                ticket.session.publish_cookies(self.session)
                if response.status_code == 401:
                    self._invalidate()
        return response

    @staticmethod
    def tag_precondition(response):
        # A returned ETag alone does not prove that PATCH honors If-Match.
        # No production conditional-write contract has been verified.
        return None

    def _authenticate(self, pending, generation, view, auth):
        """One caller performs the login. Peers share its success or failure."""
        failure = None
        try:
            self._login(view.http, auth)
            with self._state:
                if generation == self._generation:
                    view.publish_cookies(self.session)
                    self.authenticated = True
        except BaseException as exc:
            # Every waiter, including the leader, observes the outcome via result().
            failure = exc
        with self._state:
            self._login_pending = None
            # A password change supersedes the old login, including its rejection.
            if failure is None or (
                generation != self._generation and isinstance(failure, PlatformError)
            ):
                pending.set_result(None)
            else:
                pending.set_exception(failure)

    def _authenticated_view(self):
        while True:
            with self._state:
                generation = self._generation
                if self.authenticated:
                    return generation, RequestSessionView(self.session)
                pending = self._login_pending
                leader = pending is None
                if leader:
                    auth = self._auth()
                    view = RequestSessionView(self.session)
                    self._login_pending = pending = Future()
            if leader:
                self._authenticate(pending, generation, view, auth)
            pending.result()

    @property
    def catalog_account(self):
        with self._state:
            return self._account if self._account is not None else self._auth()[0]

    def request(self, method, path, *, params=None, json=None):
        started = time.monotonic()
        with self._state:
            if self._closing:
                raise PlatformError("platform session is closed")
            self._inflight += 1
        try:
            record_observation("session_lock_wait", method, path,
                               (time.monotonic() - started) * 1000)
            return self._request(method, path, params=params, json=json)
        finally:
            with self._state:
                self._inflight -= 1
                if not self._inflight:
                    self._state.notify_all()

    def _request(self, method, path, *, params, json):
        url = self._url(path)
        attempts = 2 if method in {"GET", "OPTIONS"} else 1
        for _ in range(attempts):
            generation, view = self._authenticated_view()
            try:
                response = observe_request(
                    "http_request", method, path, view.http.request,
                    method, url, params=params, json=json, timeout=40, allow_redirects=False
                )
            except requests.RequestException as exc:
                raise PlatformError(
                    f"platform request failed: {type(exc).__name__}"
                ) from exc
            with self._state:
                if generation == self._generation:
                    # A 401 may itself expire a cookie before reauthentication.
                    view.publish_cookies(self.session)
                    if response.status_code == 401:
                        self._invalidate()
            if response.status_code != 401:
                break
        return response

    def close(self):
        with self._state:
            self._closing = True
            self._state.wait_for(lambda: not self._inflight)
            if not self._closed:
                self._closed = True
                self.authenticated = False
                self.session.close()
