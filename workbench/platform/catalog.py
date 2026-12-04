"""Read-only platform-backed workbench catalog; uses the shared BRAIN session."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from threading import RLock
from alpha_research.state.store import atomic_write_json
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.catalog_error_codes import classify_catalog_failure
from alpha_research.state.capacity import SlotAdmissionError
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.workflows.regular.scope import dataset_category, category_matches


CATALOG_TTL = timedelta(days=7)


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


class PlatformCatalog:
    """Account-scoped, durable read-through cache, independent of case receipts.

    The workbench may reuse a valid research snapshot, but never rewrites it:
    an active research case can depend on its exact checksum.
    """
    def __init__(self, service):
        self.service = service
        self.lock = RLock()
        self.root = Path(service.state_root) / "platform" / "workbench-catalog"

    @staticmethod
    def _valid_time(observed):
        try:
            value = datetime.fromisoformat(observed)
            if value.utcoffset() is None:
                return False
            age = datetime.now(timezone.utc) - value
            return timedelta(0) <= age < CATALOG_TTL
        except (TypeError, ValueError, OverflowError):
            return False

    @staticmethod
    def _valid_value(key, value):
        if key[0] == "settings":
            return (isinstance(value, list) and bool(value)
                    and all(isinstance(row, dict)
                            and isinstance(row.get("region"), str) and row["region"]
                            and type(row.get("delay")) is int and row["delay"] in (0, 1)
                            and isinstance(row.get("universes"), list)
                            and all(isinstance(u, str) and u for u in row["universes"])
                            for row in value))
        if key[0] == "datasets":
            return (isinstance(value, list)
                    and all(isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]
                            for row in value)
                    and len({row["id"] for row in value}) == len(value))
        if key[0] == "dataset-detail":
            return (isinstance(value, dict) and value.get("id") == key[1]
                    and isinstance(dataset_category(value.get("category")), str)
                    and bool(dataset_category(value.get("category"))))
        return False

    def _cache_path(self, account, origin, key):
        # HMAC account namespace comes from the runtime, never raw credentials.
        # Hash query keys to avoid path traversal and ambiguous filenames.
        return self.root / account / _digest(origin)[:16] / (key[0] + "-" + _digest(list(key)) + ".json")

    def _file_value(self, path, identity, key):
        try:
            if path.is_symlink():
                return None
            record = json.loads(path.read_text(encoding="utf-8"))
            if (not isinstance(record, dict) or record.get("schema_version") != 1
                    or record.get("identity") != identity or record.get("complete") is not True
                    or not self._valid_time(record.get("fetched_at"))
                    or not self._valid_value(key, record.get("value"))
                    or record.get("sha256") != _digest({"value": record["value"],
                                                       "fetched_at": record["fetched_at"],
                                                       "identity": identity})):
                return None
            return record["value"], record["fetched_at"]
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            return None

    def _existing_dataset_snapshot(self, runtime, key):
        if key[0] != "datasets":
            return None
        _, region, delay, universe = key
        scope = SimulationSettings.scope({"region": region, "delay": delay, "universe": universe})
        relative = Path("catalogs", scope["region"], str(scope["delay"]), scope["universe"], "datasets.json")
        path = runtime.snapshots.path_for(relative)
        if not path.is_file() or path.is_symlink():
            return None
        expected = {"region": region, "delay": delay, "universe": universe,
                    "instrument_type": "EQUITY", "source": runtime.transport.client.base_url + "/data-sets"}
        snapshot, _, _ = runtime.snapshots.cached(path, expected, "rows")
        if snapshot is None:
            return None
        observed = snapshot["metadata"]["fetched_at"]
        if self._valid_time(observed) and self._valid_value(key, snapshot["rows"]):
            return snapshot["rows"], observed
        return None

    def _read(self, key, load, refresh=False):
        with self.lock:
            if self.service.closing.is_set():
                raise PlatformError("shared runtime closing")
            runtime = self.service.catalog
            account = self.service.identity.namespace()
            origin = runtime.transport.client.base_url
            if (not isinstance(account, str) or len(account) != 64
                    or any(ch not in "0123456789abcdef" for ch in account)
                    or not isinstance(origin, str) or not origin):
                raise PlatformError("catalog account identity unavailable")
            identity = {"account_namespace": account, "origin": origin, "query": list(key)}
            path = self._cache_path(account, origin, key)
            if not refresh:
                cached = self._file_value(path, identity, key)
                if key[0] == "settings" and cached is not None:
                    return cached[0], cached[1], "file_cache"
                canonical = self._existing_dataset_snapshot(runtime, key)
                if canonical is not None:
                    if cached == canonical:
                        return canonical[0], canonical[1], "file_cache"
                    cached = canonical
                elif key[0] == "datasets":
                    # Choice-cache bytes cannot substitute for the canonical
                    # research snapshot. Prepare that snapshot on a cache miss.
                    cached = None
            else:
                cached = None
            if cached is None:
                value = load(runtime)
                canonical = self._existing_dataset_snapshot(runtime, key)
                if key[0] == "datasets" and (canonical is None or canonical[0] != value):
                    raise PlatformError("catalog preparation did not publish canonical dataset snapshot")
                observed = canonical[1] if canonical is not None else datetime.now(timezone.utc).isoformat()
                source = "brain_api"
            else:
                value, observed = cached
                source = "research_snapshot"
            if not self._valid_value(key, value):
                raise PlatformError("platform catalog response invalid or incomplete")
            if path.is_symlink() or any(parent.is_symlink() for parent in path.parents
                                        if parent == self.root or self.root in parent.parents):
                raise PlatformError("catalog cache path is symlinked")
            atomic_write_json(path, {"schema_version": 1, "identity": identity,
                                     "complete": True, "fetched_at": observed, "value": value,
                                     "sha256": _digest({"value": value, "fetched_at": observed,
                                                        "identity": identity})})
            return value, observed, source

    def settings(self, refresh=False):
        def load(runtime):
            result = runtime.setting_options()
            scopes = {}
            if not isinstance(result, dict) or not isinstance(result.get("instrument_options"), list):
                raise PlatformError("invalid platform settings envelope")
            for row in result["instrument_options"]:
                if not isinstance(row, dict):
                    raise PlatformError("invalid platform settings row")
                if row.get("InstrumentType") != "EQUITY":
                    continue
                region, delay, universes = row.get("Region"), row.get("Delay"), row.get("Universe")
                if (not isinstance(region, str) or not region or type(delay) is not int
                        or delay not in (0, 1) or not isinstance(universes, list)
                        or any(not isinstance(v, str) or not v for v in universes)):
                    raise PlatformError("invalid platform settings")
                scopes.setdefault((region, delay), set()).update(universes)
            if not scopes:
                raise PlatformError("no supported EQUITY scope")
            return [{"region": region, "delay": delay, "universes": sorted(universes)}
                    for (region, delay), universes in sorted(scopes.items())]
        rows, observed, cache_status = self._read(("settings",), load, refresh)
        return {"source": "BRAIN", "observed_at": observed,
                "cache_status": cache_status, "scopes": rows}

    def _prepare(self, command, params, label):
        """Fill a missing/invalid snapshot without leaking upstream error text."""
        try:
            return self.service.catalog_maintenance.prepare(command, params)
        except (OSError, RuntimeError, ValueError) as exc:
            if isinstance(exc, SlotAdmissionError):
                reason = "存在运行中研究，目录暂不能更新"
            elif isinstance(exc, PlatformError) and str(exc) == (
                "unresolved platform occupancy blocks catalog replacement"
            ):
                reason = "存在未决平台回执，已有无效快照暂不能替换"
            else:
                reason = classify_catalog_failure(exc)
            raise ValueError(f"自动准备{label}失败（{reason}），请稍后重试") from exc

    def datasets(self, region, delay=1, universe=None, category=None, refresh=False):
        if not isinstance(region, str) or not region or type(delay) is not int or delay != 1:
            raise ValueError("Regular 数据目录需要有效 Region 与 Delay 1")
        scopes = self.settings()["scopes"]
        universes = sorted({v for row in scopes if row["region"] == region and row["delay"] == delay
                            for v in row["universes"]})
        if not universes or (universe is not None and universe not in universes):
            raise ValueError("Region / Universe 不属于平台有效范围")
        requested = [universe] if universe is not None else universes
        datasets, categories, times, cache_sources, uncategorized = {}, {}, [], [], set()
        missing = []
        for current in requested:
            def load(runtime, current=current):
                params = {"region": region, "delay": delay, "universe": current}
                if refresh:
                    return self.service.catalog_maintenance.pull("get_datasets", params)
                return self._prepare("get_datasets", params,
                                     f"{region}/D{delay}/{current} 数据集目录")
            rows, observed, cache_status = self._read(("datasets", region, delay, current), load, refresh)
            cache_sources.append(cache_status)
            if cache_status == "choice_cache":
                missing.append(current)
            if rows is None:
                missing.append(current)
                continue
            times.append(observed)
            for row in rows:
                value = row.get("category")
                key = dataset_category(value)
                # Workbench discovery must remain bounded by the paginated
                # Dataset catalog. Do not issue one detail request per Dataset
                # merely to decorate the selector; the research workflow performs
                # exact detail verification when it actually needs that evidence.
                label = value.get("name") if isinstance(value, dict) else key
                if not isinstance(key, str) or not key:
                    uncategorized.add(row["id"])
                if isinstance(key, str) and key:
                    categories.setdefault(key, label if isinstance(label, str) and label else key)
                if category is not None and not category_matches(value, category):
                    continue
                item = datasets.setdefault(row["id"], {"id": row["id"], "name": row.get("name") or row["id"],
                                                       "categories": set(), "universes": set()})
                item["universes"].add(current)
                if isinstance(key, str) and key:
                    item["categories"].add(key)
        if not missing and category is not None and category not in categories and category not in categories.values():
            raise ValueError("Category 不属于当前平台数据目录")
        distinct_sources = set(cache_sources)
        cache_status = (next(iter(distinct_sources)) if len(distinct_sources) == 1
                        else "mixed")
        return {"source": "BRAIN", "observed_at": min(times) if times else None,
                "complete": not missing, "missing_universes": missing,
                "cache_status": cache_status,
                "cache_hits": sum(source in {"file_cache", "research_snapshot", "choice_cache"} for source in cache_sources),
                "cache_misses": sum(source == "brain_api" for source in cache_sources),
                "region": region, "delay": delay, "universe": universe,
                "uncategorized_count": len(uncategorized),
                "categories": [{"id": key, "name": label} for key, label in sorted(categories.items())],
                "datasets": [{**item, "categories": sorted(item["categories"]), "universes": sorted(item["universes"])}
                             for item in sorted(datasets.values(), key=lambda row: row["id"])]}

    def pull_fields(self, region, delay, universe, dataset_ids):
        if (not isinstance(dataset_ids, list) or not dataset_ids
                or any(not isinstance(value, str) or not value for value in dataset_ids)
                or len(set(dataset_ids)) != len(dataset_ids)):
            raise ValueError("请选择至少一个 Dataset")
        result = self.datasets(region, delay, universe)
        if not result["complete"]:
            raise ValueError("Dataset 目录自动准备未完成，请重试")
        rows = {row["id"]: row for row in result["datasets"]}
        if any(dataset not in rows for dataset in dataset_ids):
            raise ValueError("Dataset 不属于当前范围")
        with self.lock:
            output = []
            for dataset in dataset_ids:
                self.service.catalog_maintenance.prepare("get_dataset_details", {"dataset_id": dataset})
                for current in rows[dataset]["universes"]:
                    fields = self.service.catalog_maintenance.prepare("get_datafields", {"region": region,
                        "delay": delay, "universe": current, "dataset_id": dataset})
                    output.append({"dataset_id": dataset, "universe": current,
                                   "field_count": len(fields)})
            return {"items": output}

    def pull_operators(self):
        with self.lock:
            return {"operator_count": len(self.service.catalog_maintenance.prepare("get_operators", {}))}

    def validate_request(self, workflow, request):
        region = request.get("region")
        if region is None and workflow == "optimization":
            return
        delay = request.get("delay", 1) if workflow == "regular" else request.get("delay")
        allowed = [row for row in self.settings()["scopes"] if row["region"] == region
                   and (delay is None or row["delay"] == delay)]
        if not allowed:
            raise ValueError("Region / Delay 不属于平台有效范围")
        if workflow != "regular":
            return
        universe = request.get("universe")
        if universe is not None and not any(universe in row["universes"] for row in allowed):
            raise ValueError("Universe 不属于所选 Region / Delay")
        category, selected = request.get("category"), request.get("dataset_ids", [])
        result = self.datasets(region, delay, universe, category)
        if not result["complete"]:
            raise ValueError("数据集目录自动准备未完成：" + ", ".join(result["missing_universes"]))
        ids = {row["id"] for row in result["datasets"]}
        if not ids or any(value not in ids for value in selected):
            raise ValueError("当前平台范围无可用数据集，或所选 Dataset / Category 已失效")
        self._validate_research_catalogs(region, delay, result["datasets"], selected)

    def _validate_research_catalogs(self, region, delay, datasets, selected):
        """Reuse or prepare every requested combination before creating a task."""
        runtime = self.service.catalog
        requests = [("get_operators", {}, "算子目录")]
        for row in datasets:
            dataset = row["id"]
            if selected and dataset not in selected:
                continue
            requests.append(("get_dataset_details", {"dataset_id": dataset},
                             f"{dataset} 数据集详情"))
            for universe in row["universes"]:
                requests.append(("get_datafields", {"region": region, "delay": delay,
                    "universe": universe, "dataset_id": dataset},
                    f"{dataset} {region}/D{delay}/{universe} 字段目录"))
        missing = []
        for command, params, label in requests:
            query = CatalogQuery.create(command, params, runtime.transport.client.base_url)
            for attempt in range(2):
                snapshot, _, reason = runtime.snapshots.cached(
                    runtime.snapshots.path_for(query.relative), query.expected, query.rows_key)
                if snapshot is not None and command == "get_dataset_details":
                    rows = snapshot[query.rows_key]
                    if len(rows) != 1 or rows[0]["id"] != params["dataset_id"]:
                        snapshot, reason = None, "详情与 Dataset 不符"
                if snapshot is not None:
                    break
                if attempt == 0:
                    self._prepare(command, params, label)
            if snapshot is None:
                missing.append(f"{label}（{reason}）")
        if missing:
            detail = "；".join(missing[:12])
            if len(missing) > 12:
                detail += f"；另有 {len(missing) - 12} 项目录未就绪"
            raise ValueError("研究目录自动准备后仍未就绪：" + detail)
