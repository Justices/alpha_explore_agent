"""Borrow the account's HTTP adapters without sharing mutable response cookies."""

from copy import copy

from requests.cookies import RequestsCookieJar


def _by_key(jar):
    return {(cookie.domain, cookie.path, cookie.name): cookie for cookie in jar}


class RequestSessionView:
    """One send. The owner serializes snapshot and publication, never network I/O."""

    def __init__(self, owner):
        jar = getattr(owner, "cookies", None)
        if not isinstance(jar, RequestsCookieJar):
            # Stateless injected transports have no requests cookie state.
            self.http = owner
            return

        # Session.request reads the configured defaults and adapters, but even
        # a GET can write to Session.cookies. Never close this borrowed view.
        self.http = copy(owner)
        self.http.cookies = jar.copy()
        self.http.cookies.set_policy(copy(jar.get_policy()))
        self._source = _by_key(jar)
        self._sent = _by_key(self.http.cookies)

    def publish_cookies(self, owner):
        if self.http is owner:
            return
        received = _by_key(self.http.cookies)
        if received == self._sent:
            return
        current = _by_key(owner.cookies)
        # CookieJar replaces individual Cookie objects on Set-Cookie. Only
        # apply changed keys that still refer to the version we started with.
        for key in self._sent.keys() | received.keys():
            cookie = received.get(key)
            if cookie is self._sent.get(key) or current.get(key) is not self._source.get(key):
                continue
            if cookie is None:
                owner.cookies.clear(*key)
            else:
                owner.cookies.set_cookie(copy(cookie))
