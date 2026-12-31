"""A generation-bound BRAIN session. Only the simulation sender can issue a timeout observation."""

from contextlib import ExitStack, contextmanager, nullcontext
from datetime import datetime, timezone
import hashlib
import json
from uuid import uuid4

import requests

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json


@contextmanager
def verified_channel(client, namespace, closing, *, login, handoff=None):
    if closing():
        raise PlatformError("Runtime closing")
    with ExitStack() as stack:
        authentication = handoff("authentication", uuid4().hex) if login and handoff else nullcontext(True)
        with authentication as allowed:
            if not allowed:
                raise PlatformError("Runtime closing")
            session = stack.enter_context(client.verified_session(login=login))
        if fingerprint_json({"origin": client.base_url, "brain_user_id": session.subject}) != namespace:
            raise PlatformError("Wrong Runtime account")
        yield SessionChannel(client, session, closing, handoff=handoff)


class SessionChannel:
    def __init__(self, client, session, closing, *, handoff=None):
        self._client = client
        self._session = session
        self._closing = closing
        self._handoff = handoff
        self._used = False

    def _deliver(self, method, path, kind, reference, **params):
        # The client calls this once at the transport boundary, after validating
        # the original HTTP session. No second call can reuse the delivery turn.
        entered = False
        with ExitStack() as transfer:
            def closed():
                nonlocal entered
                if entered or self._closing() or not reference:
                    return True
                entered = True
                return self._handoff is None or not transfer.enter_context(self._handoff(kind, reference))

            return self._client.verified_request(self._session, method, path, delivery_closed=closed, **params)

    def validate(self):
        if self._closing():
            raise PlatformError("Runtime closing")
        self._client.require_session(self._session)

    def read(self, path, *, retry_advice=False):
        self.validate()
        try:
            response = self._client.verified_request(self._session, "GET", path)
            if (retry_advice and response.status_code in (429, 503)
                    and getattr(response, "headers", {}).get("Retry-After") is not None):
                return response
            if not 200 <= response.status_code < 300:
                raise PlatformError("Readback requires a verified session")
            return response
        except requests.RequestException as error:
            raise PlatformError("Original request readback unavailable") from error

    def request(self, method, path):
        if method != "GET":
            raise PlatformError("Read-only operation")
        return self.read(path)

    @staticmethod
    def json(response):
        try:
            return response.json()
        except ValueError as error:
            raise PlatformError("Malformed platform response") from error

    def tag_precondition(self, response):
        return self._client.tag_precondition(response)

    def append_tags(self, path, merged, version, attempt_id):
        if not version:
            raise PlatformError("Safe tag merge unavailable")
        self.validate()
        try:
            response = self._deliver("PATCH", path, "tag", attempt_id, headers={"If-Match": version},
                                     json={"tags": merged})
            if not 200 <= response.status_code < 300:
                raise PlatformError("Tag update unconfirmed")
        except requests.RequestException as error:
            raise PlatformError("Tag update unconfirmed") from error

    def prepare(self, attempt):
        self.validate()
        raw = attempt["sealed_request"].encode("utf-8")
        request = json.loads(raw)
        payload = request["body"]
        if (hashlib.sha256(raw).hexdigest() != attempt["binding"]["request_sha256"]
                or request["intent_id"] != attempt["intent_id"]
                or (payload if isinstance(payload, list) else [payload]) != attempt["member_payloads"]):
            raise PlatformError("Request changed after admission")
        body = canonical_json_bytes(payload)
        binding = dict(attempt["binding"], generation=self._session.generation,
                       wire_sha256=hashlib.sha256(body).hexdigest())
        return body, binding

    def post(self, body, approved):
        self.validate()
        binding = approved["binding"]
        if (self._used or not approved["marker_id"] or self._session.generation != binding["generation"]
                or hashlib.sha256(body).hexdigest() != binding["wire_sha256"]):
            raise PlatformError("Submission approval mismatch")
        self._used = True
        try:
            response = self._deliver("POST", "/simulations", "simulation", approved["attempt_id"],
                                     data=body, headers={"Content-Type": "application/json"})
        except requests.ConnectTimeout:
            return None, dict(operation="POST_SIMULATIONS", target=self._client.base_url + "/simulations",
                stage="connect", kind="ConnectTimeout", observed_at=datetime.now(timezone.utc).isoformat(),
                binding=binding, attempt_id=approved["attempt_id"], marker_id=approved["marker_id"])
        except requests.RequestException:
            return None, None
        return response, None
