"""Identities shared by catalog consumers, the account runtime and persistence."""

from dataclasses import dataclass
from datetime import datetime
import re
from uuid import UUID


BRAIN_ORIGIN = "https://api.worldquantbrain.com"
CATALOG_KINDS = ("settings", "datasets", "fields", "operators", "themes")


class CatalogStorageError(RuntimeError):
    """Safe to report across the CLI boundary. Never include connector messages."""

    def __init__(self, code, diagnostic=None):
        super().__init__(code)
        self.code = code
        self.diagnostic = diagnostic


def _required(*values):
    if any(not isinstance(v, str) or not v.strip() or "\x00" in v for v in values):
        raise CatalogStorageError("INVALID_CATALOG_IDENTITY")


@dataclass(frozen=True)
class CatalogBinding:
    project_key: str
    origin: str
    account_namespace: str
    source_type: str

    def __post_init__(self):
        _required(self.project_key, self.origin, self.account_namespace)
        if (not re.fullmatch("[0-9a-f]{64}", self.account_namespace)
                or self.source_type not in ("LIVE", "SYNTHETIC", "OFFLINE_DOMAIN_MOCK")):
            raise CatalogStorageError("INVALID_CATALOG_IDENTITY")

    def validate_workspace(self, *, require_live_project=False):
        base, marker, suffix = self.project_key.partition("/brain/")
        live = self.source_type == "LIVE" and self.origin == BRAIN_ORIGIN
        if marker and (not base.strip() or not live or suffix != self.account_namespace):
            raise CatalogStorageError("CATALOG_BINDING_NOT_FOUND")
        if require_live_project and live and not marker:
            raise CatalogStorageError("CATALOG_BINDING_MISMATCH")


@dataclass(frozen=True)
class CatalogKey:
    kind: str
    region: str | None = None
    delay: int | None = None
    universe: str | None = None
    dataset_id: str | None = None

    def __post_init__(self):
        if self.kind not in CATALOG_KINDS:
            raise CatalogStorageError("INVALID_CATALOG_KIND")
        if self.kind in ("datasets", "fields"):
            _required(self.region, self.universe)
            if type(self.delay) is not int or self.delay not in (0, 1):
                raise CatalogStorageError("INVALID_CATALOG_SCOPE")
        elif any(x is not None for x in (self.region, self.delay, self.universe)):
            raise CatalogStorageError("INVALID_CATALOG_SCOPE")
        if self.kind == "fields":
            _required(self.dataset_id)
        elif self.dataset_id is not None:
            raise CatalogStorageError("INVALID_CATALOG_SCOPE")

    def scope(self):
        if self.region is None:
            return {}
        return {"instrument_type": "EQUITY", "region": self.region,
                "delay": self.delay, "universe": self.universe}

    @property
    def rows_key(self):
        return {"settings": "instrument_options", "datasets": "rows"}.get(self.kind, self.kind)


@dataclass(frozen=True)
class CatalogVersion:
    project_id: UUID
    account_id: UUID
    source_type: str
    key: CatalogKey
    catalog_id: UUID
    observed_at: datetime | None
    scope_id: UUID | None = None


@dataclass(frozen=True)
class CatalogDocument:
    key: CatalogKey
    observed_at: datetime
    raw: bytes
    members_json: str | None
    count: int


@dataclass(frozen=True)
class EvidenceOwner:
    kind: str
    owner_id: str
    retention_key: str

    def __post_init__(self):
        _required(self.kind, self.owner_id, self.retention_key)


@dataclass(frozen=True)
class CatalogUse:
    version: CatalogVersion
    usage_key: str
    members: tuple[str, ...] | None = None

    def __post_init__(self):
        _required(self.usage_key)
        if self.version.observed_at is None:
            raise CatalogStorageError("CATALOG_NOT_OBSERVED")
        if self.members is not None:
            if not isinstance(self.members, tuple) or not self.members or self.version.key.kind == "settings":
                raise CatalogStorageError("INVALID_CATALOG_SELECTION")
            _required(*self.members)
            if len(set(self.members)) != len(self.members):
                raise CatalogStorageError("INVALID_CATALOG_SELECTION")

@dataclass(frozen=True)
class FrozenCatalog:
    evidence_id: UUID
    raw: bytes
    source_sha: str
    member_keys: tuple[str, ...]
    source_ordinals: tuple[int, ...]
