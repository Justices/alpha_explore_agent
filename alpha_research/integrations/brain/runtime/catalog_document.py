"""Seal a complete Runtime response, preserving native rows and their order."""

from datetime import datetime, timezone
from hashlib import sha256

from alpha_research.domain.catalog import catalog_member_key
from alpha_research.domain.catalog_storage import CatalogDocument
from alpha_research.domain.field_filters import field_catalog_metadata
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.state.fingerprint import canonical_json_bytes, canonical_json_text


def _field_extras(row):
    values = field_catalog_metadata(row)
    columns = {
        "coverage": "coverage", "dateCoverage": "date_coverage", "userCount": "user_count",
        "alphaCount": "alpha_count", "dateCreated": "date_created",
        "pyramidMultiplier": "pyramid_multiplier",
    }
    invalid = [key for key, name in columns.items()
               if row.get(key) is not None and values[name] is None]
    if values["underutilized"] is None and any(
        row.get(key) is not None for key in ("underutilized", "isUnderutilized")
    ):
        invalid.append("underutilized")
    extra = {"invalid_keys": invalid}
    themes = values["themes"]
    has_ids = themes is not None and all(
        isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip()
        for item in themes
    )
    if not has_ids and values["theme"] is not None:
        extra["theme_flag"] = values["theme"]
    return extra


def _members(key, rows):
    seen = set()
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise PlatformError("invalid catalog entry")
        identity = row.get("name" if key.kind == "operators" else "id")
        if not isinstance(identity, str) or not identity.strip():
            raise PlatformError("missing catalog identity")
        if key.kind == "fields":
            dataset = row.get("dataset")
            if (not isinstance(dataset, dict) or dataset.get("id") != key.dataset_id
                    or not isinstance(row.get("type"), str) or not row["type"].strip()):
                raise PlatformError("invalid field identity or Dataset")
        if key.region is not None:
            for name, expected in key.scope().items():
                name = "instrumentType" if name == "instrument_type" else name
                if name in row and (type(row[name]) is not type(expected) or row[name] != expected):
                    raise PlatformError("catalog row scope mismatch")
        canonical = canonical_json_bytes(row)
        digest = sha256(canonical).hexdigest()
        member_key = catalog_member_key(key.kind, identity, digest)
        if member_key in seen:
            raise PlatformError("duplicate catalog entry")
        seen.add(member_key)
        item = {"canonical_json": canonical.decode("utf-8"), "definition_sha": digest}
        if key.kind == "fields":
            item.update(_field_extras(row))
        result.append(item)
    return canonical_json_text(result)


def complete_document(key, payload, expected, namespace):
    rows = payload[key.rows_key]
    if not isinstance(rows, list) or (key.kind in ("settings", "operators") and not rows):
        raise PlatformError("catalog response is unavailable")
    if key.kind == "settings":
        if (payload.get("total_combinations") != len(rows)
                or not payload.get("simulation_settings_schema")
                or any(not isinstance(row, dict) or type(row.get("Delay")) is not int for row in rows)):
            raise PlatformError("incomplete settings response")
        members = None
    else:
        members = _members(key, rows)
    observed = datetime.now(timezone.utc)
    header = {**expected, "account_namespace": namespace, "complete": True,
              "count": len(rows), "fetched_at": observed.isoformat()}
    raw = canonical_json_bytes({**payload, "metadata": header})
    return CatalogDocument(key, observed, raw, members, len(rows))
