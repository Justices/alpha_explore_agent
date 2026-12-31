"""Validate complete platform responses and publish their typed projections atomically."""

from datetime import datetime
import json
from zoneinfo import ZoneInfo

from alpha_research.domain.field_filters import field_catalog_metadata
from .catalog import SCOPE, SOURCES, catalog_source, dataset_parent_sha
from .common import digest, encoded, instant, require


def _text(value):
    if value is None or isinstance(value, str):
        return value
    return encoded(value).decode()


def _string(value):
    return isinstance(value, str) and value.strip()


def _settings(db, rows, schema):
    require(isinstance(schema, dict) and schema)
    scopes, regional = {}, {}
    for item in rows:
        inst, region, delay = item["InstrumentType"], item["Region"], item["Delay"]
        universes, choices = item["Universe"], item["Neutralization"]
        require(_string(inst) and _string(region) and type(delay) is int
                and all(isinstance(v, list) and v and all(map(_string, v)) for v in (universes, choices)))
        require(regional.setdefault((inst, region), choices) == choices)
        for universe in universes:
            key = inst, region, delay, universe
            require(key not in scopes)
            scopes[key] = dict(zip(SCOPE, key))
    parameters = []
    for key, spec in schema.items():
        require(_string(key) and isinstance(spec, dict))
        choices = spec.get("choices")
        require(_string(spec.get("type")) or choices)
        if "choices" in spec:
            require(isinstance(choices, (list, dict)) and choices)
        values = None
        if isinstance(choices, list):
            values = [_text(c.get("value")) for c in choices]
            require(all(map(_string, values)))
        if key not in ("instrumentType", "region", "delay", "universe", "neutralization"):
            parameters.append(_parameter(key, None, None, values, spec))
    for (inst, region), choices in regional.items():
        parameters.append(_parameter("neutralization", inst, region, choices, schema.get("neutralization", {})))
    for old in db.rows("platform_scope", columns=("scope_id", *SCOPE)):
        if not scopes.pop(tuple(old[k] for k in SCOPE), None):
            db.delete("platform_scope", old)
    db.insert_many("platform_scope", list(scopes.values()))
    db.remove_all("platform_simulation_setting")
    db.insert_many("platform_simulation_setting", parameters)


def _parameter(key, inst, region, choices, spec):
    def bound(name):
        raw = spec.get(name)
        if type(raw) in (float, int) or spec.get("type") in ("integer", "float", "number"):
            return float(raw) if raw is not None else None
        return None

    return dict(setting_key=key, instrument_type=inst, region=region, choices=choices, value_type=spec.get("type"),
                min_value=bound("minValue"), max_value=bound("maxValue"), default_value=_text(spec.get("default")))


def _scope(scope, row):
    for field in SCOPE:
        key = "instrumentType" if field == "instrument_type" else field
        if key in row:
            require(row[key] == scope[field] and type(row[key]) is type(scope[field]))


def _theme_ids(items):
    if isinstance(items, list) and all(isinstance(t, dict) and _string(t.get("id")) for t in items):
        return [t["id"] for t in items]
    return None


def _dataset(row):
    require(not isinstance(row.get("data"), list))
    data = dict(name=row.get("name"), description=row.get("description"), date_coverage=row.get("dateCoverage"),
                coverage=row.get("coverage"), value_score=row.get("valueScore"), user_count=row.get("userCount"),
                alpha_count=row.get("alphaCount"), field_count=row.get("fieldCount"),
                pyramid_multiplier=row.get("pyramidMultiplier"), underutilized=row.get("underutilized"),
                theme_ids=_theme_ids(row.get("themes")), date_updated=row.get("dateUpdated"),
                research_papers=row.get("researchPapers") if isinstance(row.get("researchPapers"), list) else None)
    for group in ("category", "subcategory"):
        obj = row.get(group)
        for key in ("id", "name"):
            data[group + "_" + key] = obj.get(key) if isinstance(obj, dict) else None
    return data


def _field(row, meta, parent):
    require(row["dataset"]["id"] == parent["dataset_id"])
    for group in ("dataset", "category", "subcategory"):
        obj = row.get(group)
        for key in (("name",) if group == "dataset" else ("id", "name")):
            column = key if group == "dataset" else group + "_" + key
            if isinstance(obj, dict) and obj.get(key) is not None:
                require(obj[key] == parent[column])
    native = field_catalog_metadata(row)
    created = native["date_created"]
    if created and len(created) == 10:
        created = datetime.fromisoformat(created).replace(tzinfo=ZoneInfo("America/New_York"))
    data = {k: native[k] for k in ("coverage", "date_coverage", "user_count", "alpha_count", "pyramid_multiplier",
                                    "underutilized", "units")}
    return dict(data, field_id=row["id"], description=row.get("description"), storage_type=row["type"],
                theme_ids=_theme_ids(row.get("themes")), theme_flag=meta.get("theme_flag"),
                date_created=created, invalid_keys=meta.get("invalid_keys", []))


def _theme(row):
    datasets = row.get("recommendedDatasets")
    articles = row.get("recommendedArticles")
    require((row.get("powerPool") is None or type(row["powerPool"]) is bool)
            and (datasets is None or _theme_ids(datasets) is not None)
            and (articles is None or isinstance(articles, list)))
    return dict(theme_id=row["id"], name=row.get("name"), multiplier=row.get("multiplier"),
                power_pool=row.get("powerPool"), announcement_date=row.get("announcementDate"),
                start_date=row.get("startDate"), end_date=row.get("endDate"), requirements=_text(row.get("requirements")),
                recommended_datasets=datasets, recommended_articles=articles,
                multiplier_description=row.get("multiplierDescription"))


def _operator(row):
    return dict(operator_name=row["name"], category=row.get("category"), definition=row.get("definition"),
                description=row.get("description"), documentation=row.get("documentation"), access_level=row.get("level"),
                scopes=row.get("scope") if isinstance(row.get("scope"), list) else None)


def _members(db, kind, source, scope, items, metadata):
    require(len(items) == len(metadata))
    incoming, ids = [], set()
    for n, (row, meta) in enumerate(zip(items, metadata), 1):
        key = row["name" if kind == "operators" else "id"]
        sha = digest(encoded(row))
        identity = (key, sha) if kind == "operators" else key
        require(_string(key) and identity not in ids and meta["definition_sha"] == sha
                and meta["canonical_json"].encode() == encoded(row))
        ids.add(identity)
        if scope:
            _scope(scope, row)
        if kind == "datasets":
            data = dict(_dataset(row), scope_id=source["scope_id"], dataset_id=key)
        elif kind == "fields":
            data = dict(_field(row, meta, source), dataset_key=source["dataset_key"])
        elif kind == "operators":
            data = _operator(row)
        else:
            data = _theme(row)
        incoming.append(dict(data, ordinal=n, definition_sha=sha))
    if kind == "datasets":
        remaining = {r["dataset_id"]: r for r in incoming}
        for old in db.rows("platform_dataset", scope_id=source["scope_id"], columns=("dataset_key", "dataset_id")):
            replacement = remaining.pop(old["dataset_id"], None)
            if replacement:
                db.update("platform_dataset", old, **replacement)
            else:
                db.delete("platform_dataset", old)
        db.insert_many("platform_dataset", list(remaining.values()))
    else:
        table = {"fields": "platform_field", "operators": "platform_operator", "themes": "platform_theme"}[kind]
        db.remove_all(table, **({"dataset_key": source["dataset_key"]} if kind == "fields" else {}))
        db.insert_many(table, incoming)


def publish_catalog(db, version, document):
    kind = version.key.kind
    table, source, scope = catalog_source(db, kind, version.catalog_id)
    current = source[kind + "_at"]
    observed = document.observed_at
    require(observed and observed <= db.now())
    require(current == version.observed_at and (current is None or current < observed), "40001")
    account = db.require("platform_account", columns=("origin", "account_namespace"))
    doc = json.loads(document.raw)
    rows, header = doc[version.key.rows_key], doc["metadata"]
    require(header.get("source") == account["origin"] + SOURCES[kind]
            and header.get("account_namespace") == account["account_namespace"] and header.get("complete") is True
            and instant(header["fetched_at"]) == observed and isinstance(rows, list)
            and type(header["count"]) is int and header["count"] == document.count == len(rows)
            and (rows or kind not in ("settings", "operators")))
    if scope:
        require(all(header[k] == scope[k] for k in SCOPE) and header.get("dataset") == source.get("dataset_id"))
        _scope(scope, doc.get("scope") or {})
    if kind == "settings":
        _settings(db, rows, doc["simulation_settings_schema"])
    else:
        _members(db, kind, source, scope, rows, json.loads(document.members_json))
    values = {kind + "_at": observed, kind + "_bytes": document.raw}
    if kind == "fields":
        values.update(fields_sha=digest(document.raw), fields_parent_sha=dataset_parent_sha(source))
    db.update(table, source, **values)
    return observed
