"""The sole authenticated HTTP session for a BRAIN account."""

import json
import os
import time
from threading import RLock
from urllib.parse import urljoin, urlsplit

import requests

from alpha_research.state.paths import expand_path
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.observations import (
    observe_request, record_observation,
)


class BrainHttpClient:
    """One in-memory session using injected credentials or the selected file."""

    base_url = "https://api.worldquantbrain.com"

    def __init__(self, session=None, *, credentials=None):
        self._credentials = None
        self._account = None
        if credentials is not None:
            if not isinstance(credentials, dict) or not all(
                isinstance(credentials.get(key), str) and credentials[key].strip()
                for key in ("username", "password")
            ):
                raise PlatformError("BRAIN credentials input is invalid")
            self._credentials = credentials["username"], credentials["password"]
        self.session = session or requests.Session()
        self._closed = False
        # requests.Session contains mutable cookies and authentication state.
        # One client owns it; serialize HTTP calls, not remote simulation waits.
        self._session_lock = RLock()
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
        with self._session_lock:
            if self._closed or replacement[0] != self.catalog_account:
                raise ValueError("当前工作区已绑定另一个 BRAIN 账号")
            if replacement != self._credentials:
                self._credentials = replacement
                self.authenticated = False
                self.session.cookies.clear()

    @classmethod
    def configured_account(cls):
        """Resolve the configured account without creating a transport session."""
        return cls._file_credentials()[0]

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

    def _login(self):
        auth = self._auth()
        try:
            response = observe_request(
                "http_request", "POST", "/authentication", self.session.post,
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
            raise PlatformError(
                f"BRAIN authentication failed: HTTP {response.status_code}"
            )
        self.authenticated = True

    @property
    def catalog_account(self):
        with self._session_lock:
            return self._account if self._account is not None else self._auth()[0]

    def request(self, method, path, *, params=None, json=None):
        started = time.monotonic()
        with self._session_lock:
            record_observation("session_lock_wait", method, path,
                               (time.monotonic() - started) * 1000)
            return self._request_locked(method, path, params=params, json=json)

    def _request_locked(self, method, path, *, params=None, json=None):
        if self._closed:
            raise PlatformError("platform session is closed")
        url = self._url(path)
        if not self.authenticated:
            self._login()
        try:
            response = observe_request(
                "http_request", method, path, self.session.request,
                method, url, params=params, json=json, timeout=40, allow_redirects=False
            )
            if response.status_code == 401:
                self.authenticated = False
                if method in {"GET", "OPTIONS"}:
                    self._login()
                    response = observe_request(
                        "http_request", method, path, self.session.request,
                        method,
                        url,
                        params=params,
                        json=json,
                        timeout=40,
                        allow_redirects=False,
                    )
        except requests.RequestException as exc:
            raise PlatformError(
                f"platform request failed: {type(exc).__name__}"
            ) from exc
        return response

    def close(self):
        with self._session_lock:
            if not self._closed:
                self._closed = True
                self.authenticated = False
                self.session.close()
