"""Platform catalog snapshots, settings and admission evidence responsibilities for the shared BRAIN PlatformRuntime."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
from alpha_research.progress import write_progress
from alpha_research.simulation.matching import SETTING_KEYS
from alpha_research.simulation.cache import BacktestCache, BacktestCacheError
from alpha_research.state.store import StopSignals, atomic_write_json, file_sha256, read_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.integrations.brain.catalog_error_codes import catalog_stage
from alpha_research.expressions.validator import regular_operator_names, validate
from alpha_research.integrations.brain.common import PlatformError, ManualCatalogRequired, _component


class CatalogMixin:
    def _settings_schema(self):
        response = self._json(self._request("OPTIONS", "/simulations"))
        try:
            schema = response["actions"]["POST"]["settings"]["children"]
        except (KeyError, TypeError) as exc:
            raise PlatformError("platform simulation settings schema is unavailable") from exc
        if not isinstance(schema, dict):
            raise PlatformError("platform simulation settings schema is unreadable")
        return schema

    def _setting_options(self, *, include_schema=False):
        schema = self._settings_schema()
        try:
            types = schema["instrumentType"]["choices"]
            regions = schema["region"]["choices"]["instrumentType"]
            delays = schema["delay"]["choices"]["instrumentType"]
            universes = schema["universe"]["choices"]["instrumentType"]
            neutral = schema["neutralization"]["choices"]["instrumentType"]
            rows = []
            for kind in types:
                kind = kind["value"]
                for region in regions[kind]:
                    region = region["value"]
                    for delay in delays[kind]["region"][region]:
                        rows.append({"InstrumentType": kind, "Region": region,
                                     "Delay": delay["value"],
                                     "Universe": [x["value"] for x in universes[kind]["region"][region]],
                                     "Neutralization": [x["value"] for x in neutral[kind]["region"][region]]})
        except (KeyError, TypeError, IndexError) as exc:
            raise PlatformError("platform scope choices are unreadable") from exc
        if not rows:
            raise PlatformError("platform scope choices are empty")
        result = {"instrument_options": rows, "total_combinations": len(rows)}
        if include_schema:
            result["simulation_settings_schema"] = schema
        return result

    @staticmethod
    def _catalog_layout(relative):
        if relative.parts[0] == "fields":
            return Path("data_fields", *relative.parts[1:])
        if relative == Path("catalogs", "operators.json"):
            return Path("operator", relative.name)
        return Path("datasets", *relative.parts[1:])

    def _account_namespace(self, key_path=None):
        key_path = key_path or self._shared_state / "platform" / ".catalog-snapshot-key"
        if key_path not in self._account_namespaces:
            account = getattr(self.client, "catalog_account", None)
            if not isinstance(account, str) or not account:
                return None
            key_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(os.urandom(32))
            key = key_path.read_bytes()
            if len(key) != 32:
                raise PlatformError("catalog snapshot identity key is unreadable")
            self._account_namespaces[key_path] = hmac.new(
                key, account.encode("utf-8"), hashlib.sha256).hexdigest()
        return self._account_namespaces[key_path]

    def _catalog_snapshot_path(self, relative):
        return self._snapshot_root / self._catalog_layout(relative)

    def _platform_backtest_cache(self):
        namespace = self._account_namespace()
        if namespace is None:
            raise PlatformError("BRAIN account identity is required for the backtest cache")
        return BacktestCache(self._shared_state / "platform" / "backtests" / namespace / "completed.cache")

    def _cached_catalog(self, path, expected, rows_key):
        if path is None:
            return None, None, "缓存不存在"
        try:
            payload = path.read_bytes()
            snapshot = json.loads(payload.decode("utf-8"))
        except FileNotFoundError:
            return None, None, "缓存不存在"
        except (OSError, ValueError):
            return None, None, "缓存无效或无法读取"
        if not isinstance(snapshot, dict):
            return None, None, "缓存内容或范围校验失败"
        metadata, rows = snapshot.get("metadata"), snapshot.get(rows_key)
        account = self._account_namespace(self._snapshot_root / ".catalog-snapshot-key")
        if isinstance(metadata, dict) and (account is None or metadata.get("account_namespace") != account):
            return None, None, "缓存账号校验不通过"
        identity = "name" if rows_key == "operators" else "id"
        if (not isinstance(metadata, dict)
                or any(metadata.get(name) != value for name, value in expected.items())
                or metadata.get("complete") is not True
                or not isinstance(rows, list) or type(metadata.get("count")) is not int
                or metadata["count"] != len(rows)
                or any(not isinstance(row, dict) or not isinstance(row.get(identity), str)
                       or not row[identity].strip() for row in rows)
                or (not rows if rows_key == "operators"
                    else len({row["id"] for row in rows}) != len(rows))):
            return None, None, "缓存内容或范围校验失败"
        try:
            fetched = datetime.fromisoformat(metadata["fetched_at"])
            if fetched.utcoffset() is None:
                return None, None, "快照时间缺少时区"
            age = datetime.now(timezone.utc) - fetched
            if age < timedelta(0):
                return None, None, "快照时间晚于当前时间"
            if age > self.CATALOG_MAX_AGE:
                return None, None, "缓存已过期"
        except (KeyError, ValueError, TypeError):
            return None, None, "快照时间无效"
        return snapshot, hashlib.sha256(payload).hexdigest(), None

    def pull_catalog(self, command, params):
        """Explicit metadata maintenance, never creates a research case."""
        with SingleWriterLock(self._snapshot_root / ".catalog.lock"):
            if command == "get_dataset_details":
                return self._dataset_detail(params, pull=True)
            if command not in {"get_datasets", "get_datafields", "get_operators"}:
                raise PlatformError("unsupported manual catalog pull")
            return self._catalog(command, params, pull=True)

    def _dataset_detail(self, params, *, pull=False):
        dataset = _component(params.get("dataset_id"), "Dataset ID")
        endpoint = "/data-sets/" + dataset
        path = self._snapshot_root / "dataset_details" / (dataset + ".json")
        expected = {"source": self.client.base_url + endpoint, "dataset": dataset}
        snapshot, _, _ = self._cached_catalog(path, expected, "rows")
        if not pull:
            if snapshot is None or len(snapshot["rows"]) != 1 or snapshot["rows"][0]["id"] != dataset:
                raise ManualCatalogRequired("manual dataset detail pull required")
            return snapshot["rows"][0]
        row = self._json(self._request("GET", endpoint))
        if not isinstance(row, dict) or row.get("id") != dataset:
            raise PlatformError("dataset detail is unavailable")
        account = self._account_namespace(self._snapshot_root / ".catalog-snapshot-key")
        if account is None:
            raise PlatformError("BRAIN account identity is required for catalog snapshots")
        atomic_write_json(path, {"metadata": {**expected, "account_namespace": account,
                           "complete": True, "count": 1,
                           "fetched_at": datetime.now(timezone.utc).isoformat()},
                           "rows": [row]})
        return row

    def _catalog(self, command, params, *, pull=False):
        with catalog_stage("CATALOG_CASE"):
            root = None if pull else self._require_case()
        if command == "get_operators":
            label = "算子目录"
            endpoint, rows_key = "/operators", "operators"
            relative = Path("catalogs", "operators.json")
            expected = {"source": self.client.base_url + endpoint}
        else:
            with catalog_stage("CATALOG_SCOPE"):
                scope = self._scope(params)
            scope_path = Path(scope["region"], str(scope["delay"]), scope["universe"])
            dataset = (_component(params.get("dataset_id"), "Dataset ID")
                       if command == "get_datafields" else None)
            scope_label = f"{scope['region']} / D{scope['delay']} / {scope['universe']}"
            label = f"字段目录 {scope_label} / {dataset}" if dataset else f"数据集目录 {scope_label}"
            endpoint = "/data-fields" if dataset else "/data-sets"
            rows_key = "fields" if dataset else "rows"
            relative = (Path("fields") / scope_path / f"{dataset}.json" if dataset
                        else Path("catalogs") / scope_path / "datasets.json")
            expected = {"region": scope["region"], "delay": scope["delay"],
                        "universe": scope["universe"], "instrument_type": scope["instrumentType"],
                        "source": self.client.base_url + endpoint}
            if dataset:
                expected["dataset"] = dataset
        with catalog_stage("CATALOG_ACCOUNT_IDENTITY"):
            account = self._account_namespace(self._snapshot_root / ".catalog-snapshot-key")
            if account is None:
                raise PlatformError("BRAIN account identity is required for catalog snapshots")
        cache_path = self._catalog_snapshot_path(relative)
        with catalog_stage("CATALOG_SNAPSHOT_READ"):
            force = pull or (params.get("refresh") is True and not self.manual_catalog_only)
            snapshot, digest, reason = ((None, None, "请求强制刷新") if force
                                else self._cached_catalog(cache_path, expected, rows_key))
        if snapshot is None:
            if self.manual_catalog_only and not pull:
                write_progress(f"{label} · {reason} · 请在工作台手动拉取")
                raise ManualCatalogRequired("manual catalog pull required")
            write_progress(f"{label} · {reason}，正在向 BRAIN 拉取完整目录")
            try:
                if rows_key == "operators":
                    with catalog_stage("CATALOG_REMOTE_OPERATORS"):
                        rows = self._operator_rows(self._json(self._request("GET", endpoint)))
                else:
                    query = {**scope, "dataset.id": dataset} if dataset else scope
                    with catalog_stage("CATALOG_REMOTE_PAGINATION"):
                        rows = self._paginate(endpoint, query)
            except PlatformError:
                write_progress(f"{label} · BRAIN 拉取失败")
                raise
            metadata = {**expected, "account_namespace": account,
                        "complete": True, "count": len(rows),
                        "fetched_at": datetime.now(timezone.utc).isoformat()}
            snapshot = {"metadata": metadata, rows_key: rows}
            if rows_key == "rows":
                snapshot["scope"] = scope
            try:
                with catalog_stage("CATALOG_SNAPSHOT_WRITE"):
                    atomic_write_json(cache_path, snapshot)
            except OSError:
                write_progress(f"{label} · 快照写入失败 · {cache_path}")
                raise
            with catalog_stage("CATALOG_SNAPSHOT_CHECKSUM"):
                digest = file_sha256(cache_path)
            event = "快照已写入"
        else:
            event = "命中缓存"
        write_progress(f"{label} · {event} · {snapshot['metadata']['count']} 条 · "
                       f"拉取时间 {snapshot['metadata']['fetched_at']} · {cache_path}")
        if root is not None:
            with catalog_stage("CATALOG_REFERENCE_WRITE"):
                atomic_write_json(root / relative.with_suffix(".ref.json"), {
                    "snapshot_ref": str(cache_path), "sha256": digest,
                    "fetched_at": snapshot["metadata"]["fetched_at"]})
        return snapshot[rows_key]

    @staticmethod
    def _operator_rows(payload):
        rows = payload
        if isinstance(payload, dict):
            rows = (None if payload.get("error") else next(
                (payload[key] for key in ("operators", "results", "data", "items")
                 if isinstance(payload.get(key), list)), None))
        if (not isinstance(rows, list) or not rows
                or any(not isinstance(row, dict) or not isinstance(row.get("name"), str)
                       or not row["name"].strip() for row in rows)):
            raise PlatformError("platform operator catalog is unavailable")
        return [{**row, "scope": [row["scope"]]} if isinstance(row.get("scope"), str)
                else row for row in rows]

    @staticmethod
    def validate_simulation_settings(settings):
        required = ("instrument_type", "region", "universe", "delay", "decay", "neutralization",
                    "truncation", "pasteurization", "unit_handling", "nan_handling",
                    "language", "visualization", "test_period", "max_trade")
        if not isinstance(settings, dict) or any(settings.get(key) is None for key in required):
            raise PlatformError("complete effective simulation settings are required")
        if settings["instrument_type"] != "EQUITY" or settings["language"] != "FASTEXPR":
            raise PlatformError("only explicitly validated EQUITY FASTEXPR settings are supported")
        if set(settings) - set(required):
            raise PlatformError("unsupported simulation setting cannot be preserved")
        _component(settings["region"], "region")
        _component(settings["universe"], "universe")
        for name in ("neutralization", "pasteurization", "unit_handling", "nan_handling", "max_trade"):
            _component(settings[name], name)
        if type(settings["delay"]) is not int or settings["delay"] not in (0, 1):
            raise PlatformError("invalid simulation delay")
        if type(settings["decay"]) is not int or settings["decay"] < 0:
            raise PlatformError("invalid simulation decay")
        truncation = settings["truncation"]
        try:
            valid_truncation = (isinstance(truncation, (int, float)) and not isinstance(truncation, bool)
                                and math.isfinite(truncation) and 0 <= truncation <= 1)
        except OverflowError:
            valid_truncation = False
        if not valid_truncation:
            raise PlatformError("invalid simulation truncation")
        if type(settings["visualization"]) is not bool:
            raise PlatformError("invalid simulation visualization setting")
        if not isinstance(settings["test_period"], str) or not settings["test_period"].strip():
            raise PlatformError("invalid simulation test period")
        return {"compatible": True, "entry_point": "local_platform_runtime"}

    @staticmethod
    def _platform_settings(settings):
        return {SETTING_KEYS.get(key, key): value for key, value in settings.items()}

    def _admission_catalog(self, relative, expected, rows_key, label):
        root = self._require_case()
        ref_path = root / relative.with_suffix(".ref.json")
        reference = self._load(ref_path)
        path = self._catalog_snapshot_path(relative)
        snapshot, digest, _ = self._cached_catalog(path, expected, rows_key)
        if (not isinstance(reference, dict) or snapshot is None
                or reference.get("snapshot_ref") != str(path)
                or reference.get("sha256") != digest):
            raise PlatformError(f"{label} snapshot changed or expired after research admission")
        return snapshot

    def _admission(self, request):
        settings = request["settings"]
        relative = (Path("fields") / settings["region"] / str(settings["delay"])
                    / settings["universe"] / f"{request['dataset_id']}.json")
        expected = {"region": settings["region"], "delay": settings["delay"],
                    "universe": settings["universe"], "instrument_type": settings["instrument_type"],
                    "dataset": request["dataset_id"], "complete": True}
        snapshot = self._admission_catalog(
            relative, {**expected, "source": self.client.base_url + "/data-fields"},
            "fields", "field")
        metadata, fields = snapshot.get("metadata"), snapshot.get("fields")
        if (not isinstance(metadata, dict) or any(metadata.get(k) != v for k, v in expected.items())
                or not isinstance(fields, list) or metadata.get("count") != len(fields)):
            raise PlatformError("exact-scope field snapshot is unavailable")
        operators = self._admission_catalog(
            Path("catalogs", "operators.json"), {"source": self.client.base_url + "/operators"},
            "operators", "operator").get("operators")
        if not isinstance(operators, list) or not operators:
            raise PlatformError("operator snapshot is unavailable")
        names = regular_operator_names(operators)
        if not names:
            raise PlatformError("REGULAR operator scope evidence is unavailable")
        catalog = {}
        by_id = {}
        for row in fields:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                raise PlatformError("field snapshot is malformed")
            owner = row.get("dataset")
            owner = owner.get("id") if isinstance(owner, dict) else owner
            if owner == request["dataset_id"] and row.get("type") in {"MATRIX", "VECTOR"} and row.get("description"):
                catalog[row["id"]] = {"dataset": owner, "type": row["type"]}
                by_id[row["id"]] = row
        admissions = []
        for variant in request["variants"]:
            if not isinstance(variant, dict) or variant.get("dataset", request["dataset_id"]) != request["dataset_id"]:
                raise PlatformError("simulation batch mixes Datasets")
            verdict = validate(variant.get("expression"), request["dataset_id"], catalog, names,
                               operator_definitions=operators)
            if verdict.get("verdict") != "PASS" or not verdict.get("fields"):
                raise PlatformError("expression failed local field or operator validation")
            fields_used = [by_id[field] for field in verdict["fields"]]
            if (request.get("origin_alpha_id") or request["label"].startswith("probe_")) and any(
                    not isinstance(row.get("coverage"), (int, float)) or isinstance(row.get("coverage"), bool)
                    or not math.isfinite(row["coverage"]) or not 0 <= row["coverage"] <= 1
                    for row in fields_used):
                raise PlatformError("field coverage evidence is unavailable")
            research = variant.get("research")
            required = ("idea", "data_rationale", "operator_rationale", "field_relationship",
                        "settings_rationale", "expected_behavior", "failure_criterion")
            if not isinstance(research, dict) or any(not isinstance(research.get(k), str) or not research[k].strip() for k in required):
                raise PlatformError("pre-backtest research evidence is incomplete")
            admissions.append({"passed": True, "dataset": request["dataset_id"],
                "scope": {"region": settings["region"], "delay": settings["delay"],
                          "universe": settings["universe"], "instrument_type": settings["instrument_type"]},
                "fields": fields_used, "failures": [], "validation": verdict})
        return admissions
