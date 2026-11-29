"""Read-only platform-backed workbench catalog; uses the shared BRAIN session."""
from datetime import datetime, timezone
from threading import RLock
from time import monotonic
from alpha_research.integrations.brain.runtime import PlatformRuntime, PlatformError
from alpha_research.integrations.brain.service import SharedClient
from alpha_research.workflows.regular.scope import dataset_category, category_matches


class PlatformCatalog:
    def __init__(self, service, ttl=120):
        self.service = service
        self.ttl = ttl
        self.lock = RLock()
        self.cache = {}

    def _read(self, key, load, refresh=False):
        with self.lock:
            if self.service.closing.is_set():
                raise PlatformError("shared runtime closing")
            old = self.cache.get(key)
            if not refresh and old and monotonic() - old[0] < self.ttl:
                return old[1], old[2]
            runtime = PlatformRuntime(self.service.state_root, client=SharedClient(self.service.client))
            try:
                value = load(runtime)
            finally:
                runtime.close()
            observed = datetime.now(timezone.utc).isoformat()
            self.cache[key] = (monotonic(), value, observed)
            return value, observed

    def settings(self, refresh=False):
        def load(runtime):
            result = runtime.dispatch("get_platform_setting_options", {})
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
        rows, observed = self._read(("settings",), load, refresh)
        return {"source": "BRAIN", "observed_at": observed, "scopes": rows}

    def datasets(self, region, delay=1, universe=None, category=None, refresh=False):
        if not isinstance(region, str) or not region or type(delay) is not int or delay != 1:
            raise ValueError("Regular 数据目录需要有效 Region 与 Delay 1")
        scopes = self.settings(refresh)["scopes"]
        universes = sorted({v for row in scopes if row["region"] == region and row["delay"] == delay
                            for v in row["universes"]})
        if not universes or (universe is not None and universe not in universes):
            raise ValueError("Region / Universe 不属于平台有效范围")
        requested = [universe] if universe is not None else universes
        datasets, categories, times, uncategorized = {}, {}, [], set()
        for current in requested:
            def load(runtime, current=current):
                return runtime._paginate("/data-sets", runtime._scope(
                    {"region": region, "delay": delay, "universe": current}))
            rows, observed = self._read(("datasets", region, delay, current), load, refresh)
            times.append(observed)
            for row in rows:
                value = row.get("category")
                key = dataset_category(value)
                if not isinstance(key, str) or not key:
                    # Some catalog responses omit the category. Use the same
                    # read-only detail fallback as Regular scope discovery.
                    dataset_id = row["id"]
                    def detail(runtime, dataset_id=dataset_id):
                        return runtime.dispatch("get_dataset_details", {"dataset_id": dataset_id})
                    try:
                        data, _ = self._read(("dataset-detail", dataset_id), detail, refresh)
                        if isinstance(data, dict) and data.get("id") == dataset_id:
                            value = data.get("category")
                            key = dataset_category(value)
                    except (OSError, RuntimeError, KeyError, TypeError):
                        pass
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
        if category is not None and category not in categories and category not in categories.values():
            raise ValueError("Category 不属于当前平台数据目录")
        return {"source": "BRAIN", "observed_at": min(times), "complete": True,
                "region": region, "delay": delay, "universe": universe,
                "uncategorized_count": len(uncategorized),
                "categories": [{"id": key, "name": label} for key, label in sorted(categories.items())],
                "datasets": [{**item, "categories": sorted(item["categories"]), "universes": sorted(item["universes"])}
                             for item in sorted(datasets.values(), key=lambda row: row["id"])]}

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
        ids = {row["id"] for row in result["datasets"]}
        if not ids or any(value not in ids for value in selected):
            raise ValueError("当前平台范围无可用数据集，或所选 Dataset / Category 已失效")
