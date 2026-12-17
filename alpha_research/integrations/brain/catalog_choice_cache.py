"""Existing account-scoped catalog choice cache and canonical snapshot reconciliation."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from threading import RLock
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import atomic_write_json
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.settings import SimulationSettings
from alpha_research.integrations.brain.catalog_discovery import dataset_category


CATALOG_TTL = timedelta(days=7)


_digest = fingerprint_json


class CatalogChoiceCache:
    """Account-scoped, durable read-through cache, independent of case receipts.

    Consumers may refresh the latest shared catalog. Active research keeps
    its pinned version; prior bytes survive publication for legacy references.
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
        if key[0] == "field-filter":
            dataset = key[4]
            return (isinstance(value, list) and all(
                isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]
                and (row["dataset"].get("id") if isinstance(row.get("dataset"), dict)
                     else row.get("dataset")) == dataset for row in value)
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
        snapshot, digest, _ = runtime.snapshots.cached(path, expected, "rows")
        if snapshot is None:
            return None
        observed = snapshot["metadata"]["fetched_at"]
        if self._valid_time(observed) and self._valid_value(key, snapshot["rows"]):
            return snapshot["rows"], observed, digest
        return None

    def read(self, key, load, refresh=False):
        return self.read_with_snapshot(key, load, refresh)[:3]

    def read_with_snapshot(self, key, load, refresh=False):
        """Keep the SHA of the exact canonical Dataset snapshot behind the choices."""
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
            canonical = None
            if not refresh:
                cached = self._file_value(path, identity, key)
                if key[0] in {"settings", "field-filter"} and cached is not None:
                    return cached[0], cached[1], "file_cache", None
                canonical = self._existing_dataset_snapshot(runtime, key)
                if canonical is not None:
                    if cached == canonical[:2]:
                        return canonical[0], canonical[1], "file_cache", canonical[2]
                    cached = canonical[:2]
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
            return value, observed, source, canonical[2] if canonical is not None else None

