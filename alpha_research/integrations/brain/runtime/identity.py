"""AccountIdentity owns its injected platform capabilities."""

import hashlib
import hmac
import os
from alpha_research.integrations.brain.common import PlatformError


class AccountIdentity:
    def __init__(self, client, shared_state):
        self.client = client
        self.shared_state = shared_state
        self.namespaces = {}

    def namespace(self, key_path=None):
        key_path = key_path or self.shared_state / "platform" / ".catalog-snapshot-key"
        if key_path not in self.namespaces:
            account = getattr(self.client, "catalog_account", None)
            if not isinstance(account, str) or not account:
                return None
            key_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                descriptor = os.open(
                    key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                )
            except FileExistsError:
                pass
            else:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(os.urandom(32))
            key = key_path.read_bytes()
            if len(key) != 32:
                raise PlatformError("catalog snapshot identity key is unreadable")
            self.namespaces[key_path] = hmac.new(
                key, account.encode("utf-8"), hashlib.sha256
            ).hexdigest()
        return self.namespaces[key_path]
