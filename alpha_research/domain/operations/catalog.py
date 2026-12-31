"""Account catalogs. Keep the original response and the exact members consumed by research."""

from datetime import timedelta
import json
from uuid import uuid4

from alpha_research.domain.catalog import catalog_member_key
from alpha_research.domain.catalog_storage import CATALOG_KINDS, CatalogStorageError, FrozenCatalog

from .common import Facts, digest, encoded, require

TTL = timedelta(days=7)
SCOPE = ("instrument_type", "region", "delay", "universe")
PARENT = ("name", "category_id", "category_name", "subcategory_id", "subcategory_name")
SOURCES = {"settings": "/simulations", "operators": "/operators", "themes": "/themes",
           "fields": "/data-fields", "datasets": "/data-sets"}
def catalog_fresh_at(observed, at_time, mode):
    if observed is None or observed > at_time:
        return False
    age = at_time - observed
    return age < TTL if mode == "choice" else mode == "snapshot" and age <= TTL


def dataset_parent_sha(dataset):
    return digest(encoded([dataset.get("dataset_name", dataset.get("name")), *(dataset[k] for k in PARENT[1:])]))


def dataset_source_matches(dataset):
    return dataset["fields_parent_sha"] == dataset_parent_sha(dataset)


def scope_options(db: Facts, parameters=None, **scope):
    """Neutralizations belong to one instrument and region, across delays and universes."""
    if parameters is None:
        parameters = db.settings.find(setting_key="neutralization",
                             columns=("setting_key", "instrument_type", "region", "choices"))
    choices = {(p["instrument_type"], p["region"]): p["choices"] for p in parameters
               if p["setting_key"] == "neutralization" and p["choices"]}
    for row in db.scope_choices.find(columns=("scope_id", *SCOPE, "observed_at"), **scope):
        key = row["instrument_type"], row["region"]
        if key in choices:
            yield dict(row, neutralizations=choices[key])


def catalog_observation(db: Facts, key):
    """Resolve an account-bound identity and its parent evidence without loading the payload."""
    scope = key.scope()
    stamp = key.kind + "_at"
    if not scope:
        account = db.accounts.get(columns=(stamp,))
        if not account:
            raise CatalogStorageError("CATALOG_NOT_FOUND")
        return db.account_id, None, account[stamp], {}
    if key.kind == "datasets":
        row = next(scope_options(db, **scope), None)
        if not row:
            raise CatalogStorageError("CATALOG_PARENT_NOT_FOUND")
        version = db.scopes.require(scope_id=row["scope_id"], columns=("datasets_at",))
        return row["scope_id"], row["scope_id"], version[stamp], dict(settings_at=row["observed_at"])
    row = db.dataset_catalog.get(dataset_id=key.dataset_id, **scope,
                 columns=("dataset_key", "scope_id", "settings_at", "datasets_at", "fields_at", "fields_parent_sha", *PARENT))
    if not row:
        raise CatalogStorageError("CATALOG_PARENT_NOT_FOUND")
    parent = dict(settings_at=row["settings_at"], datasets_at=row["datasets_at"],
                  source_consistent=dataset_source_matches(row))
    return row["dataset_key"], row["scope_id"], row[stamp], parent


def project_catalog_page(kind, rows):
    """Derive display facts without collapsing unknown field metadata into false."""
    if kind == "fields":
        for row in rows:
            flag = row.pop("theme_flag")
            row["has_theme"] = flag if row["theme_ids"] is None else bool(row["theme_ids"])
    elif kind == "operators":
        for row in rows:
            row["member_key"] = catalog_member_key(kind, row["operator_name"], row["definition_sha"])
    return rows


def project_freshness(row, now):
    if "dataset_key" not in row:
        row["scope_fresh"] = catalog_fresh_at(row["observed_at"], now, "choice")
    else:
        row["source_consistent"] = dataset_source_matches(row)
        row["scope_fresh"] = catalog_fresh_at(row["settings_at"], now, "choice")
        row["dataset_fresh"] = catalog_fresh_at(row["datasets_at"], now, "choice")
        row["fields_fresh"] = catalog_fresh_at(row.get("fields_at", row.get("observed_at")), now, "choice")
    if "field_id" in row:
        row["catalog_fresh"] = all(row[k] for k in ("source_consistent", "scope_fresh", "dataset_fresh", "fields_fresh"))
        row["definition_matches"] = (row["profile_definition_sha"] == row["definition_sha"]
                                     if row["profile_id"] else None)
        if not row["profile_id"]:
            state = "MISSING"
        elif not row["definition_matches"]:
            state = "STALE"
        elif not row["source_consistent"] or row["profile_source_sha"] != row["source_sha"]:
            state = "RECHECK"
        else:
            state = row["profile_status"]
        if state in ("MISSING", "STALE", "RECHECK"):
            row["profile_id"] = None
        row["profile_state"] = state
    if "observed_at" in row:
        row["expires_at"] = row["observed_at"] + TTL if row["observed_at"] else None
    return row


def catalog_status(parent, observed, now):
    facts = dict(parent, complete=observed is not None, expires_at=observed + TTL if observed else None)
    for mode, prefix in (("choice", ""), ("snapshot", "snapshot_")):
        current = catalog_fresh_at(observed, now, mode)
        facts[mode + "_fresh"] = current
        for column, label in (("settings_at", "scope"), ("datasets_at", "dataset")):
            if column in parent:
                fresh = catalog_fresh_at(parent[column], now, mode)
                facts[label + "_" + prefix + "fresh"] = fresh
                current = current and fresh
        facts["catalog_" + prefix + "fresh"] = current and parent.get("source_consistent", True) is True
    return facts


def catalog_source(db, kind, owner):
    require(kind in SOURCES)
    if kind == "fields":
        ref = db.dataset_catalog.require(dataset_key=owner, columns=("scope_id",))
        scope = db.scopes.require(scope_id=ref["scope_id"])
        source = db.datasets.require(dataset_key=owner, scope_id=scope["scope_id"])
        return db.datasets, source, scope
    if kind == "datasets":
        scope = db.scopes.require(scope_id=owner)
        return db.scopes, scope, scope
    require(str(owner) == db.account_id)
    return db.accounts, db.accounts.require(columns=("account_id", kind+"_at", kind+"_bytes")), {}


def catalog_members(db: Facts, kind, owner, raw):
    """Reconstruct the exact ordered index from the same snapshot as the source bytes."""
    if kind == "settings":
        require(owner == db.account_id and raw)
        return [dict(member_key="settings", ordinal=1, definition_sha=digest(raw))]
    collection, column, name = {
        "datasets": (db.dataset_catalog, "scope_id", "dataset_id"),
        "fields": (db.field_catalog, "dataset_key", "field_id"),
        "operators": (db.operators, "account_id", "operator_name"),
        "themes": (db.themes, "account_id", "theme_id"),
    }[kind]
    rows = collection.find(columns=(name, "ordinal", "definition_sha"), **{column: owner})
    rows.sort(key=lambda item: item["ordinal"])
    for row in rows:
        row["member_key"] = catalog_member_key(kind, row.pop(name), row["definition_sha"])
    return rows


def _member_matches(kind, native, stored):
    name = native["name" if kind == "operators" else "id"]
    expected = stored["definition_sha"]
    return catalog_member_key(kind, name, expected) == stored["member_key"] and digest(encoded(native)) == expected


def _selection(db, kind, owner, raw, keys):
    rows = catalog_members(db, kind, owner, raw)
    if keys is None:
        return raw, rows, len(rows)
    members = {r["member_key"]: r for r in rows}
    require(kind != "settings" and keys and len(keys) == len(set(keys)) and members.keys() >= set(keys))
    native = json.loads(raw)["rows" if kind == "datasets" else kind]
    require(isinstance(native, list) and len(native) == len(rows))
    selected = [members[k] for k in keys]
    require(all(1 <= r["ordinal"] <= len(native) for r in selected))
    values = [native[r["ordinal"]-1] for r in selected]
    for row, value in zip(selected, values):
        require(_member_matches(kind, value, row))
    return encoded(values), selected, len(rows)


def freeze_catalog_input(db, kind, catalog_id, observed_at, owner_kind, owner_id, usage, retention, keys=None):
    owner = str(catalog_id)
    identity = dict(project_id=db.project_id, owner_kind=owner_kind, owner_id=str(owner_id), usage_key=usage)
    version = dict(source_catalog_id=owner, observed_at=observed_at, kind=kind,
                   selection_mode="FULL" if keys is None else "SELECTED", retention_key=retention)
    saved = db.evidence.get(**identity)
    if saved:
        require(all(saved[k] == v for k, v in version.items()))
        if keys is not None:
            members = sorted(db.members.find(evidence_id=saved["evidence_id"]), key=lambda x: x["member_pos"])
            require([m["member_key"] for m in members] == list(keys))
        return saved["evidence_id"]
    _, source, scope = catalog_source(db, kind, owner)
    now = db.now()
    require(source[kind+"_at"] == observed_at and catalog_fresh_at(observed_at, now, "snapshot"))
    if scope:
        require(catalog_fresh_at(db.accounts.require(columns=("settings_at",))["settings_at"], now, "snapshot"))
    if kind == "fields":
        require(catalog_fresh_at(scope["datasets_at"], now, "snapshot") and dataset_source_matches(source))
    raw = source[kind+"_bytes"]
    payload, members, total = _selection(db, kind, owner, raw, keys)
    source_sha = db.blob(retention, raw)
    sha = source_sha if keys is None else db.blob(retention, payload)
    eid = str(uuid4())
    dims = {k: scope.get(k) for k in SCOPE}
    dims["dataset_id"] = source.get("dataset_id")
    db.evidence.add(**identity, **version, **dims, evidence_id=eid, source_sha=source_sha,
              contract="consumed_raw_v1" if keys is None else "consumed_members_v1", bytes_sha=sha,
              query_sha=digest(encoded([db.account_id, kind, *dims.values()])), source_count=total,
              member_count=len(members), provenance={})
    db.members.add_many([dict(evidence_id=eid, member_key=m["member_key"], member_pos=i,
                                           member_count=len(members), source_ordinal=m["ordinal"],
                                           definition_sha=m["definition_sha"]) for i, m in enumerate(members, 1)])
    return eid


def _invalid():
    return CatalogStorageError("INVALID_CATALOG_EVIDENCE")


def verify_catalog_input(evidence_id, use, record, members):
    """Replay the frozen selection without consulting a newly refreshed directory."""
    require(record["kind"] in CATALOG_KINDS and record["selection_mode"] is not None)
    version, key = use.version, use.version.key
    full = use.members is None
    contract = "consumed_raw_v1" if full else "consumed_members_v1"
    raw = record["body"]
    checksum = digest(raw)
    if (record["contract"] != contract or record["kind"] != key.kind
            or record["selection_mode"] != ("FULL" if full else "SELECTED")
            or str(record["source_catalog_id"]) != str(version.catalog_id)
            or record["observed_at"] != version.observed_at
            or record["instrument_type"] != key.scope().get("instrument_type")
            or record["region"] != key.region or record["delay"] != key.delay
            or record["universe"] != key.universe or record["dataset_id"] != key.dataset_id
            or record["bytes_sha"] != checksum or (full and record["source_sha"] != checksum)):
        raise _invalid()
    keys = tuple(m["member_key"] for m in members)
    ordinals = tuple(m["source_ordinal"] for m in members)
    if (len(keys) != record["member_count"]
            or any(m["member_pos"] != i for i, m in enumerate(members, 1))
            or any(not 1 <= n <= record["source_count"] for n in ordinals)
            or (full and (len(keys) != record["source_count"] or ordinals != tuple(range(1, len(keys) + 1))))
            or (not full and keys != use.members)):
        raise _invalid()
    try:
        document = json.loads(raw.decode("utf-8"))
        if key.kind == "settings":
            if keys != ("settings",) or members[0]["definition_sha"] != checksum or not isinstance(document, dict):
                raise _invalid()
        else:
            rows = document[key.rows_key] if full else document
            if not isinstance(rows, list) or len(rows) != len(keys):
                raise _invalid()
            for row, member in zip(rows, members, strict=True):
                if not _member_matches(key.kind, row, member):
                    raise _invalid()
    except (KeyError, TypeError, ValueError, RecursionError):
        raise _invalid() from None
    return FrozenCatalog(evidence_id, raw, record["source_sha"], keys, ordinals)
