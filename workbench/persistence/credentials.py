"""Native desktop vault only. No plugin discovery, fallback file or database storage."""
from hashlib import sha256
import json
import sys


def _native_backend():
    if sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring

        backend = WinVaultKeyring()
        backend.persist = "local machine"
    elif sys.platform == "darwin":
        from keyring.backends.macOS import Keyring

        backend = Keyring()
    elif sys.platform.startswith("linux"):
        from keyring.backends.SecretService import Keyring

        backend = Keyring()
    else:
        raise OSError("Unsupported credential vault")
    if backend.priority <= 0:
        raise OSError("System credential vault unavailable")
    return backend


def system_store(environment):
    parts = [environment.get("ALPHA_RESEARCH_DB_" + name) for name in ("PROJECT", "ORIGIN", "SOURCE")]
    if not all(parts) or parts[2] != "LIVE":
        raise ValueError("A LIVE deployment is required for protected credentials")
    service = "AlphaResearch.Workbench." + sha256(json.dumps(parts).encode()).hexdigest()
    try:
        return CredentialStore(_native_backend(), service)
    except Exception:
        raise OSError("System credential vault unavailable") from None


class CredentialStore:
    def __init__(self, backend, service):
        self.backend = backend
        self.service = service

    def read(self):
        try:
            raw = self.backend.get_password(self.service, "BRAIN")
            if raw is None:
                return None
            record = json.loads(raw)
            if (not isinstance(record, dict) or set(record) != {"username", "password"}
                    or not all(isinstance(v, str) and v.strip() for v in record.values())):
                raise ValueError
            return record
        except Exception:
            raise OSError("System credential unavailable") from None

    def save(self, record):
        try:
            self.backend.set_password(self.service, "BRAIN", json.dumps(record, ensure_ascii=False))
        except Exception:
            raise OSError("System credential could not be saved") from None

    def clear(self):
        try:
            if self.backend.get_password(self.service, "BRAIN") is not None:
                self.backend.delete_password(self.service, "BRAIN")
        except Exception:
            raise OSError("System credential could not be removed") from None
