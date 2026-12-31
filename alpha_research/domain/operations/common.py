"""Value encoding, error semantics and the storage capabilities of one research transaction."""

from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from typing import ContextManager, Protocol
from uuid import UUID

from alpha_research.domain.catalog_storage import CatalogStorageError
from alpha_research.state.fingerprint import canonical_json_bytes


def reject(state="23514"):
    code = {"40001": "CATALOG_CHANGED", "42501": "DATABASE_ACCESS_DENIED",
            "55P03": "CATALOG_BUSY"}.get(state, "CATALOG_REJECTED")
    raise CatalogStorageError(code, state)


def require(condition, state="23514"):
    if not condition:
        reject(state)


def digest(raw):
    return sha256(raw).hexdigest()


def instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    require(isinstance(value, datetime) and value.utcoffset() is not None)
    return value.astimezone(timezone.utc)


def wire(value):
    if isinstance(value, dict):
        return {k: wire(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [wire(v) for v in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def encoded(value):
    return canonical_json_bytes(wire(value))


class Facts(Protocol):
    """Reads within one account. Project visibility remains explicit for shared facts."""

    account_id: str
    project_id: str

    def now(self) -> datetime: ...
    def rows(self, relation, /, *, columns=None, **keys) -> list[dict]: ...
    def one(self, relation, /, *, columns=None, **keys) -> dict | None: ...
    def require(self, relation, /, *, columns=None, **keys) -> dict: ...
    def exists(self, relation, /, **keys) -> bool: ...
    def raw(self, evidence_id) -> bytes | None: ...
    def doc(self, evidence_id): ...
    def prefetch(self, ids) -> None: ...
    def holds_runtime(self) -> bool: ...


class Records(Facts, Protocol):
    """Writes share the caller's transaction and never commit or perform external I/O."""

    def insert(self, relation, /, **fields) -> dict: ...
    def update(self, relation, /, row, **changes) -> dict: ...
    def delete(self, relation, /, row) -> None: ...
    def savepoint(self) -> ContextManager: ...
    def insert_many(self, relation, rows) -> None: ...
    def remove_all(self, relation, **keys) -> None: ...
    def blob(self, retention, raw) -> str: ...
    def proof(self, owner_type, ref, purpose, proof_kind, body, parent=None,
              source_digest=None, canonical=None, protocol=None, metadata=None,
              definition=None, scope=None) -> str: ...
