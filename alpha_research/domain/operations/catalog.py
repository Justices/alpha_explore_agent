"""Account catalogs. Keep the original response and the exact members consumed by research."""

from datetime import timedelta
import json
from uuid import uuid4

from .common import digest, encoded, require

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


def project_freshness(row, now):
    if "dataset_key" not in row:
        row["scope_fresh"] = catalog_fresh_at(row["observed_at"], now, "choice")
    else:
        row["source_consistent"] = row["fields_parent_sha"] == dataset_parent_sha(row)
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
        ref = db.require("current_dataset", dataset_key=owner, columns=("scope_id",))
        scope = db.require("platform_scope", scope_id=ref["scope_id"])
        source = db.require("platform_dataset", dataset_key=owner, scope_id=scope["scope_id"])
        return "platform_dataset", source, scope
    if kind == "datasets":
        scope = db.require("platform_scope", scope_id=owner)
        return "platform_scope", scope, scope
    require(str(owner) == db.account_id)
    return "platform_account", db.require("platform_account", columns=("account_id", kind+"_at", kind+"_bytes")), {}


def _selection(db, kind, owner, raw, keys):
    rows = db.rows("catalog_member", kind=kind, catalog_id=owner)
    rows.sort(key=lambda item: item["ordinal"])
    if keys is None:
        return raw, rows, len(rows)
    members = {r["member_key"]: r for r in rows}
    require(kind != "settings" and keys and len(keys) == len(set(keys)) and members.keys() >= set(keys))
    native = json.loads(raw)["rows" if kind == "datasets" else kind]
    selected = [members[k] for k in keys]
    values = [native[r["ordinal"]-1] for r in selected]
    for row, value in zip(selected, values):
        identity = value["name"] + "#" + row["definition_sha"] if kind == "operators" else value["id"]
        require(row["member_key"] == identity and digest(encoded(value)) == row["definition_sha"])
    return encoded(values), selected, len(rows)


def freeze_catalog_input(db, kind, catalog_id, observed_at, owner_kind, owner_id, usage, retention, keys=None):
    owner = str(catalog_id)
    identity = dict(project_id=db.project_id, owner_kind=owner_kind, owner_id=str(owner_id), usage_key=usage)
    version = dict(source_catalog_id=owner, observed_at=observed_at, kind=kind,
                   selection_mode="FULL" if keys is None else "SELECTED", retention_key=retention)
    saved = db.one("research_evidence", **identity)
    if saved:
        require(all(saved[k] == v for k, v in version.items()))
        if keys is not None:
            members = sorted(db.rows("evidence_member", evidence_id=saved["evidence_id"]), key=lambda x: x["member_pos"])
            require([m["member_key"] for m in members] == list(keys))
        return saved["evidence_id"]
    _, source, scope = catalog_source(db, kind, owner)
    now = db.now()
    require(source[kind+"_at"] == observed_at and catalog_fresh_at(observed_at, now, "snapshot"))
    if scope:
        require(catalog_fresh_at(db.require("platform_account", columns=("settings_at",))["settings_at"], now, "snapshot"))
    if kind == "fields":
        require(catalog_fresh_at(scope["datasets_at"], now, "snapshot")
                and source["fields_parent_sha"] == dataset_parent_sha(source))
    raw = source[kind+"_bytes"]
    payload, members, total = _selection(db, kind, owner, raw, keys)
    source_sha = db.blob(retention, raw)
    sha = source_sha if keys is None else db.blob(retention, payload)
    eid = str(uuid4())
    dims = {k: scope.get(k) for k in SCOPE}
    dims["dataset_id"] = source.get("dataset_id")
    db.insert("research_evidence", **identity, **version, **dims, evidence_id=eid, source_sha=source_sha,
              contract="consumed_raw_v1" if keys is None else "consumed_members_v1", bytes_sha=sha,
              query_sha=digest(encoded([db.account_id, kind, *dims.values()])), source_count=total,
              member_count=len(members), provenance={})
    db.insert_many("evidence_member", [dict(evidence_id=eid, member_key=m["member_key"], member_pos=i,
                                           member_count=len(members), source_ordinal=m["ordinal"],
                                           definition_sha=m["definition_sha"]) for i, m in enumerate(members, 1)])
    return eid
