"""Verify exact, previously consumed catalog inputs without consulting current rows."""

from contextlib import contextmanager
from hashlib import sha256
import json

from alpha_research.domain.catalog_storage import CatalogStorageError, FrozenCatalog
from alpha_research.state.fingerprint import fingerprint_json
from .sql import catalog as sql


@contextmanager
def catalog_inputs(database, *, readonly):
    with database.transaction(readonly=readonly) as session:
        yield CatalogInputReader(session) if readonly else CatalogEvidence(session)


def _invalid():
    return CatalogStorageError("INVALID_CATALOG_EVIDENCE", "23514")


def _verify(evidence_id, use, record):
    version = use.version
    key = version.key
    full = use.members is None
    contract = "consumed_raw_v1" if full else "consumed_members_v1"
    raw = record["body"]
    digest = sha256(raw).hexdigest()
    if (record["contract"] != contract or record["kind"] != key.kind
            or record["source_catalog_id"] != version.catalog_id
            or record["observed_at"] != version.observed_at
            or record["instrument_type"] != key.scope().get("instrument_type")
            or record["region"] != key.region or record["delay"] != key.delay
            or record["universe"] != key.universe or record["dataset_id"] != key.dataset_id
            or record["bytes_sha"] != digest or (full and record["source_sha"] != digest)):
        raise _invalid()
    keys = tuple(record["member_keys"] or ())
    ordinals = tuple(record["source_ordinals"] or ())
    definitions = record["definitions"] or []
    if (len(keys) != record["member_count"] or len(ordinals) != len(keys)
            or len(definitions) != len(keys)
            or any(not 1 <= n <= record["source_count"] for n in ordinals)
            or (full and (len(keys) != record["source_count"]
                          or ordinals != tuple(range(1, len(keys) + 1))))
            or (not full and keys != use.members)):
        raise _invalid()
    try:
        document = json.loads(raw.decode("utf-8"))
        if key.kind == "settings":
            if keys != ("settings",) or definitions != [digest] or not isinstance(document, dict):
                raise _invalid()
        else:
            rows = document[key.rows_key] if full else document
            if not isinstance(rows, list) or len(rows) != len(keys):
                raise _invalid()
            for row, member_key, expected in zip(rows, keys, definitions, strict=True):
                identity = row["name"] + "#" + expected if key.kind == "operators" else row["id"]
                if identity != member_key or fingerprint_json(row) != expected:
                    raise _invalid()
    except (KeyError, TypeError, ValueError, RecursionError):
        raise _invalid() from None
    return FrozenCatalog(evidence_id, raw, record["source_sha"], keys, ordinals)


class CatalogInputReader:
    def __init__(self, session):
        self._session = session

    def read_input(self, evidence_id, owner, use):
        record = self._session.catalog_row(
            use.version,
            sql.READ_CATALOG_INPUT,
            (self._session.account_id, self._session.project_id, evidence_id,
             owner.kind, owner.owner_id, use.usage_key, owner.retention_key),
        )
        if record is None:
            raise _invalid()
        return _verify(evidence_id, use, record)


class CatalogEvidence:
    def __init__(self, session):
        self._session = session
        self._reader = CatalogInputReader(session)

    def freeze_catalog_input(self, owner, use):
        version = use.version
        result = self._session.catalog_row(
            version,
            sql.FREEZE_CATALOG_INPUT,
            (version.account_id, version.project_id, version.key.kind, version.catalog_id,
             version.observed_at, owner.kind, owner.owner_id, use.usage_key, owner.retention_key,
             list(use.members) if use.members is not None else None),
        )
        # In particular, verify a replay against its original owner, scope and members.
        return self._reader.read_input(result["id"], owner, use)
