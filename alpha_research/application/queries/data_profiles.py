"""Local-only, account-bound projection of existing field knowledge."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import math
from pathlib import Path
import re

from alpha_research.knowledge.field_profiles import catalog_profile, CONTRACT, DIMENSIONS
from alpha_research.domain.field_filters import FieldFilters, field_filter_metadata
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.project_layout import ProjectLayout
from alpha_research.state.store import read_json

COMPONENT = re.compile(r"[A-Za-z0-9_-]+")
DIGEST = re.compile(r"[0-9a-f]{64}")


_safe = FS.is_symlink_free


def _read(path):
    return read_json(path) if _safe(path) else None


def _namespace(path, account):
    # Read an existing key only. A browser view cannot create an identity.
    if not isinstance(account, str) or not account or not _safe(path):
        return None
    try:
        key = FS.path(path).read_bytes()
    except OSError:
        return None
    return hmac.new(key, account.encode(), hashlib.sha256).hexdigest() if len(key) == 32 else None


def _children(path, *, files=False):
    if not _safe(path) or not FS.path(path).is_dir():
        return []
    return sorted((path / p.name for p in FS.path(path).iterdir()
                   if not p.is_symlink() and
                   (p.is_file() and p.suffix == ".json" and COMPONENT.fullmatch(p.stem)
                    if files else p.is_dir() and COMPONENT.fullmatch(p.name))), key=lambda p: p.name)


def _component(value):
    if not isinstance(value, str) or not COMPONENT.fullmatch(value):
        raise ValueError("画像范围参数无效")
    return value


def _time(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def _status(value, now):
    stamp = _time(value)
    if stamp is None or stamp > now:
        return None
    return "STALE" if now - stamp > timedelta(days=7) else "CACHED"


def _scalar(row, key):
    value = row.get(key)
    if type(value) is float and not math.isfinite(value):
        return None
    return value if type(value) in (str, int, float, bool) else None


class DataProfiles:
    def __init__(self, runtime, *, profile_root=None, now=None):
        self.root = Path(runtime.snapshot_root)
        self.profile_root = Path(profile_root or ProjectLayout.discover().catalog_root(Path(runtime.state_root).parent))
        self.now = now or datetime.now(timezone.utc)
        account = getattr(runtime.client, "catalog_account", None)
        self.catalog_account = _namespace(self.root / ".catalog-snapshot-key", account)
        self.profile_account = _namespace(Path(runtime.state_root) / "platform" / ".catalog-snapshot-key", account)
        self.origin = runtime.client.base_url

    @staticmethod
    def _folder(root, kind, scope):
        return root / kind / scope["region"] / str(scope["delay"]) / scope["universe"]

    def _snapshot(self, path, scope, dataset=None):
        if self.catalog_account is None:
            return None
        record = _read(path)
        if not isinstance(record, dict):
            return None
        meta, rows = record.get("metadata"), record.get("fields" if dataset else "rows")
        expected = {**scope, "account_namespace": self.catalog_account, "instrument_type": "EQUITY",
                    "source": self.origin + ("/data-fields" if dataset else "/data-sets")}
        if dataset:
            expected["dataset"] = dataset
        if (not isinstance(meta, dict) or any(meta.get(k) != v for k, v in expected.items())
                or meta.get("complete") is not True or not isinstance(rows, list)
                or type(meta.get("count")) is not int or meta["count"] != len(rows)
                or any(not isinstance(r, dict) or not isinstance(r.get("id"), str) or not r["id"] for r in rows)
                or len({r["id"] for r in rows}) != len(rows)):
            return None
        observed = meta.get("fetched_at")
        status = _status(observed, self.now)
        return {"rows": rows, "observed_at": observed, "status": status} if status else None

    def _datasets(self, scope):
        return self._snapshot(self._folder(self.root, "datasets", scope) / "datasets.json", scope)

    def _fields(self, scope, dataset):
        return self._snapshot(self._folder(self.root, "data_fields", scope) / (dataset + ".json"), scope, dataset)

    def scopes(self):
        if self.catalog_account is None:
            return [], False
        choices = set()
        for kind in ("datasets", "data_fields"):
            for region in _children(self.root / kind):
                for delay in _children(region):
                    if delay.name in ("0", "1"):
                        for universe in _children(delay):
                            choices.add((region.name, int(delay.name), universe.name))
        rows = []
        for region, delay, universe in sorted(choices)[:256]:
            scope = {"region": region, "delay": delay, "universe": universe}
            ds = self._datasets(scope)
            if ds is None and not any(self._fields(scope, p.stem) is not None
                    for p in _children(self._folder(self.root, "data_fields", scope), files=True)):
                continue
            rows.append({**scope, "dataset_count": len(ds["rows"]) if ds else None,
                         "observed_at": ds["observed_at"] if ds else None,
                         "status": ds["status"] if ds else "FIELD_CACHE_ONLY"})
        return rows, len(choices) > 256

    def _profile(self, scope, dataset, field):
        if self.profile_account is None:
            return None
        folder = self._folder(self.profile_root, "data_fields", scope) / dataset / "profiles"
        matches = []
        for partition in _children(folder)[:64]:
            if not DIGEST.fullmatch(partition.name):
                continue
            directory = partition / fingerprint_json(field["id"])
            latest = _read(directory / "latest.json")
            if not isinstance(latest, dict):
                continue
            digest, observed = latest.get("sha256"), latest.get("observed_at")
            if not isinstance(digest, str) or not DIGEST.fullmatch(digest) or not _status(observed, self.now):
                continue
            record = _read(directory / "versions" / (digest + ".json"))
            if not isinstance(record, dict):
                continue
            identity, profile = record.get("identity"), record.get("profile")
            try:
                if (not isinstance(identity, dict) or identity.get("contract") != CONTRACT
                        or identity.get("account_namespace") != self.profile_account
                        or identity.get("dataset_id") != dataset or not isinstance(identity.get("scope"), dict)
                        or any(identity["scope"].get(k) != v for k, v in scope.items())
                        or fingerprint_json(identity) != partition.name or fingerprint_json(record) != digest
                        or record.get("source_sha256") != fingerprint_json(field)
                        or not isinstance(profile, dict) or profile.get("field_id") != field["id"]
                        or profile.get("storage_type") != field["type"]
                        or not isinstance(profile.get("diagnostics"), dict)):
                    continue
            except (TypeError, ValueError, OverflowError):
                continue
            matches.append((_time(observed), digest, profile, identity["scope"]))
        if not matches:
            return None
        stamp, digest, profile, effective = max(matches, key=lambda row: (row[0], row[1]))
        # This is the latest matching saved profile, not a promise that all
        # constituent probe records remain fresh. Individual timestamps survive.
        diagnostic_scope = dict(effective)
        diagnostic_scope.update({"decay": 0, "neutralization": "NONE",
                                 "instrument_type": "EQUITY", "language": "FASTEXPR",
                                 "visualization": False})
        return {"profile": profile, "observed_at": stamp.isoformat(), "sha256": digest,
                "status": _status(stamp.isoformat(), self.now),
                "effective_scope": diagnostic_scope}

    def merge_catalog_fields(self, result):
        """Enrich verified directory rows without making knowledge a gate.

        The caller owns platform discovery. Do not substitute rows from an
        old snapshot for the exact field definition returned by discovery.
        """
        if not result.get("items"):
            return result
        scope, dataset = result["scope"], result["partition_dataset_id"]
        snap = self._fields(scope, dataset)
        by_id = {row["id"]: row for row in snap["rows"]} if snap else {}
        items = []
        for item in result["items"]:
            raw = by_id.get(item["id"])
            if (raw is not None and fingerprint_json(raw) == item["definition_sha256"]
                    and raw.get("type") in ("MATRIX", "VECTOR", "GROUP")):
                stored = self._profile(scope, dataset, raw)
                profile = stored["profile"] if stored else catalog_profile(raw)
            else:
                stored = None
                profile = catalog_profile({"id": item["id"], "type": item["type"],
                                           "coverage": item.get("coverage"),
                                           "dateCoverage": item.get("date_coverage"),
                                           "units": item.get("units")})
            items.append({**item,
                          "diagnostics": {key: profile["diagnostics"].get(key, {"status": "UNKNOWN"})
                                          for key in DIMENSIONS},
                          "profile_status": stored["status"] if stored else "CATALOG_ONLY",
                          "profile_observed_at": stored["observed_at"] if stored else None,
                          "profile_sha256": stored["sha256"] if stored else None,
                          "profile_scope": stored["effective_scope"] if stored else None})
        return {**result, "items": items}

    def query(self, *, kind="scopes", region=None, delay=None, universe=None,
              dataset_id=None, q="", page=1, page_size=25, field_type=None, filters=None):
        if kind not in ("scopes", "datasets", "fields") or type(page) is not int or page < 1 or type(page_size) is not int or not 1 <= page_size <= 100:
            raise ValueError("画像查询参数无效")
        if not isinstance(q, str) or len(q) > 200:
            raise ValueError("搜索内容过长")
        predicate = FieldFilters(q=q, field_type=field_type, filters=filters)
        if kind != "fields" and (predicate.field_type or predicate.criteria):
            raise ValueError("字段筛选仅适用于字段查询")
        if dataset_id is not None:
            _component(dataset_id)
        scopes, limited = self.scopes()
        base = {"kind": kind, "source": "LOCAL_CACHE_ONLY", "scopes": scopes,
                "scope_scan_limited": limited, "scope": None,
                "dataset_id": dataset_id, "items": [], "total": 0, "page": page,
                "page_size": page_size, "status": "EMPTY"}
        if kind == "scopes":
            base.update(items=scopes, total=len(scopes), status="CACHED" if scopes else "EMPTY")
            return base
        if any(v is not None for v in (region, delay, universe)):
            scope = {"region": _component(region), "delay": delay, "universe": _component(universe)}
            if type(delay) is not int or delay not in (0, 1):
                raise ValueError("Delay 无效")
        elif scopes:
            scope = {k: scopes[0][k] for k in ("region", "delay", "universe")}
        else:
            return base
        base["scope"] = scope
        catalog = self._datasets(scope)
        catalog_rows = {r["id"]: r for r in catalog["rows"]} if catalog else {}
        field_info = {}
        for path in _children(self._folder(self.root, "data_fields", scope), files=True):
            snap = self._fields(scope, path.stem)
            if snap is not None:
                field_info[path.stem] = {"cached_field_count": len(snap["rows"]),
                                        "fields_observed_at": snap["observed_at"], "fields_status": snap["status"]}
        datasets = sorted(set(catalog_rows) | set(field_info))
        needle = q.casefold()
        if kind == "datasets":
            rows = []
            for name in datasets:
                row = catalog_rows.get(name, {})
                category = row.get("category")
                if isinstance(category, dict):
                    category = category.get("name") or category.get("id")
                if needle not in (name + " " + str(row.get("name") or "") + " " + str(category or "")).casefold():
                    continue
                rows.append({"id": name, "name": _scalar(row, "name"), "category": category if isinstance(category, str) else None,
                             "description": _scalar(row, "description"), "field_count": _scalar(row, "fieldCount"),
                             "coverage": _scalar(row, "coverage"), "alpha_count": _scalar(row, "alphaCount"),
                             "observed_at": catalog["observed_at"] if name in catalog_rows else None,
                             **field_info.get(name, {})})
        else:
            dataset_id = dataset_id or next(iter(sorted(field_info)), None) or next(iter(datasets), None)
            base["dataset_id"] = dataset_id
            snap = self._fields(scope, dataset_id) if dataset_id else None
            if snap is None:
                return base
            base.update(observed_at=snap["observed_at"], status=snap["status"])
            def belongs_to_dataset(row):
                dataset = row.get("dataset") or {}
                return (dataset.get("id") if isinstance(dataset, dict) else dataset) == dataset_id
            dataset_fields = [row for row in snap["rows"] if belongs_to_dataset(row)]
            eligible_ids = sorted(r["id"] for r in dataset_fields
                                  if r.get("type") in ("MATRIX", "VECTOR")
                                  and isinstance(r.get("description"), str)
                                  and r["description"].strip())
            prestudy_index = {field_id: index for index, field_id in enumerate(eligible_ids)}
            base["prestudy_field_count"] = len(eligible_ids)
            base["filter_metadata_missing"] = predicate.missing_metadata(dataset_fields)
            rows = sorted((r for r in dataset_fields if r.get("type") in ("MATRIX", "VECTOR", "GROUP")
                           and predicate.matches(r)), key=lambda r: r["id"])
        base["total"] = len(rows)
        rows = rows[(page - 1) * page_size:page * page_size]
        if kind == "fields":
            items = []
            for row in rows:
                stored = self._profile(scope, dataset_id, row)
                profile = stored["profile"] if stored else catalog_profile(row)
                items.append({"id": row["id"], "type": row["type"], "description": _scalar(row, "description"),
                    "prestudy_eligible": row["id"] in prestudy_index,
                    "prestudy_index": prestudy_index.get(row["id"]),
                    "coverage": _scalar(row, "coverage"), "date_coverage": _scalar(row, "dateCoverage"),
                    "alpha_count": _scalar(row, "alphaCount"), "units": _scalar(row, "units"),
                    **field_filter_metadata(row),
                    "diagnostics": {key: profile["diagnostics"].get(key, {"status": "UNKNOWN"}) for key in DIMENSIONS},
                    "profile_status": stored["status"] if stored else "CATALOG_ONLY",
                    "profile_observed_at": stored["observed_at"] if stored else None,
                    "profile_sha256": stored["sha256"] if stored else None,
                    "profile_scope": stored["effective_scope"] if stored else None})
            rows = items
        base["items"] = rows
        if base["status"] == "EMPTY" and base["total"]:
            base["status"] = catalog["status"] if catalog else "FIELD_CACHE_ONLY"
        return base
