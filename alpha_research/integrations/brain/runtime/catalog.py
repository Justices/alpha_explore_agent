"""Prepare catalogs on demand and retain each case's exact evidence version."""
import time

from alpha_research.progress import write_progress
from alpha_research.integrations.brain.runtime.observations import (
    observe_request, record_observation,
)
from alpha_research.integrations.brain.catalog_error_codes import catalog_stage
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.catalog_fetch import fetch_catalog
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.integrations.brain.runtime.settings import SimulationSettings


class CatalogReader:
    def __init__(self, *, transport, workspace, snapshots, operator_root=None):
        self.transport = transport
        self.workspace = workspace
        self.snapshots = snapshots
        self.operator_root = operator_root

    @property
    def origin(self):
        return self.transport.client.base_url

    def _pin_version(self, root, query, snapshot, path, digest):
        self.snapshots.pin(root, query.relative, {
            "snapshot_ref": str(path), "sha256": digest,
            "fetched_at": snapshot["metadata"]["fetched_at"],
        })

    def knowledge_identity(self):
        account = self.snapshots.account_namespace()
        if not account:
            raise PlatformError("knowledge account identity unavailable")
        return {"account_namespace": account, "origin": self.transport.client.base_url}

    def pinned_field_partition(self, params):
        """Read only the already admitted case's exact field catalog; no fetch."""
        if self.workspace.binding is None:
            raise PlatformError("knowledge evidence requires a bound case")
        if set(params) != {"region", "delay", "universe", "dataset_id"}:
            raise PlatformError("invalid pinned field evidence request")
        origin = self.transport.client.base_url
        query = CatalogQuery.create("get_datafields", params, origin)
        pinned = self.snapshots.referenced(self.workspace.run_root, query.relative,
                                           query.expected, query.rows_key)
        if pinned is None:
            return {"status": "NOT_FOUND"}
        snapshot, _, digest = pinned
        scope = {key: query.expected[key] for key in ("region", "delay", "universe")}
        result = {"status": "AVAILABLE", "scope": scope, "rows": self._rows(query, snapshot),
                "snapshot_sha256": digest, "evidence": {"kind": "field_catalog",
                    "scope": scope, "dataset_id": params["dataset_id"], "origin": origin,
                    "account_namespace": snapshot["metadata"]["account_namespace"],
                    "sha256": digest, "observed_at": snapshot["metadata"]["fetched_at"],
                    "retained": False}}
        # The scope catalog is optional and must already be pinned by this case.
        try:
            directory = CatalogQuery.create("get_datasets", scope, origin)
            bound = self.snapshots.referenced(self.workspace.run_root, directory.relative,
                                              directory.expected, directory.rows_key)
            if bound is not None:
                catalog, _, sha = bound
                metadata = catalog["metadata"]
                members = [r for r in catalog[directory.rows_key] if r["id"] == params["dataset_id"]]
                if len(members) == 1 and metadata["account_namespace"] == result["evidence"]["account_namespace"]:
                    result.update(dataset=members[0], dataset_evidence={
                        "kind": "dataset_scope_catalog", "origin": origin, "scope": scope, "sha256": sha,
                        "account_namespace": metadata["account_namespace"], "retained": False,
                        "observed_at": metadata["fetched_at"]})
        except (KeyError, TypeError, OSError, RuntimeError, ValueError):
            pass
        return result

    def settings_schema(self):
        response = self.transport.json(
            self.transport.request("OPTIONS", "/simulations")
        )
        try:
            schema = response["actions"]["POST"]["settings"]["children"]
        except (KeyError, TypeError) as exc:
            raise PlatformError(
                "platform simulation settings schema is unavailable"
            ) from exc
        if not isinstance(schema, dict):
            raise PlatformError("platform simulation settings schema is unreadable")
        return schema


    def setting_options(self, *, include_schema=False):
        schema = self.settings_schema()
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
                        rows.append(
                            {
                                "InstrumentType": kind,
                                "Region": region,
                                "Delay": delay["value"],
                                "Universe": [
                                    x["value"]
                                    for x in universes[kind]["region"][region]
                                ],
                                "Neutralization": [
                                    x["value"] for x in neutral[kind]["region"][region]
                                ],
                            }
                        )
        except (KeyError, TypeError, IndexError) as exc:
            raise PlatformError("platform scope choices are unreadable") from exc
        if not rows:
            raise PlatformError("platform scope choices are empty")
        result = {"instrument_options": rows, "total_combinations": len(rows)}
        if include_schema:
            result["simulation_settings_schema"] = schema
        return result


    def read(self, command, params):
        if command == "get_operators":
            return observe_request("catalog_lookup", "GET", "/operators",
                                   self._read, command, params)
        return self._read(command, params)

    def _read(self, command, params):
        operator_started = time.monotonic() if command == "get_operators" else None

        def record_source(kind):
            if operator_started is not None:
                record_observation(kind, "GET", "/operators",
                                   (time.monotonic() - operator_started) * 1000)

        with catalog_stage("CATALOG_CASE"):
            root = None if self.workspace.binding is None else self.workspace.require_case()
        with catalog_stage("CATALOG_SCOPE"):
            query = CatalogQuery.create(command, params, self.transport.client.base_url)
        with catalog_stage("CATALOG_ACCOUNT_IDENTITY"):
            if self.snapshots.account_namespace() is None:
                raise PlatformError("BRAIN account identity is required for catalog snapshots")
        with catalog_stage("CATALOG_SNAPSHOT_READ"):
            pinned = (self.snapshots.referenced(root, query.relative, query.expected, query.rows_key, remember=True)
                      if root is not None else None)
            if pinned is not None:
                snapshot, path, _ = pinned
                if command != "get_operators":
                    write_progress(f"{query.label} · 命中缓存（本研究固定版本） · {snapshot['metadata']['count']} 条 · {path}")
                rows = self._rows(query, snapshot)
                record_source("catalog_case_hit")
                return rows
            # A new case binds the task's immutable version, not the latest
            # account catalog. Existing cases always keep their own evidence.
            task_root = self.operator_root if command == "get_operators" else None
            if task_root is not None:
                task_version = self.snapshots.referenced(
                    task_root, query.relative, query.expected, query.rows_key,
                    remember=True,
                )
                if task_version is not None:
                    snapshot, path, digest = task_version
                    if root is not None:
                        with catalog_stage("CATALOG_REFERENCE_WRITE"):
                            self._pin_version(root, query, snapshot, path, digest)
                    rows = self._rows(query, snapshot)
                    record_source("catalog_task_hit")
                    return rows
            path = self.snapshots.path_for(query.relative)
            snapshot, digest, reason = self.snapshots.cached(path, query.expected, query.rows_key)
        fetched = snapshot is None
        if fetched:
            scope = "/".join(str(query.expected[key]) for key in ("region", "delay", "universe")
                             if key in query.expected)
            write_progress(f"{query.label} {scope} · {reason} · agent 正在从 BRAIN 获取")
            rows = fetch_catalog(self.transport, query)
            with catalog_stage("CATALOG_SNAPSHOT_WRITE"):
                self.snapshots.save(query, rows)
                snapshot, digest, _ = self.snapshots.cached(path, query.expected, query.rows_key)
                if snapshot is None:
                    raise PlatformError("prepared catalog snapshot is invalid")
            write_progress(f"{query.label} · 快照已写入 · {len(rows)} 条 · {path}")
        else:
            write_progress(f"{query.label} · 命中缓存 · {snapshot['metadata']['count']} 条 · {path}")
        rows = self._rows(query, snapshot)
        if root is not None or task_root is not None:
            with catalog_stage("CATALOG_REFERENCE_WRITE"):
                path, digest = self.snapshots.archive(path)
                # Persist the task binding before the first case reference so
                # a restart or later case cannot silently adopt a newer version.
                if task_root is not None:
                    self._pin_version(task_root, query, snapshot, path, digest)
                if root is not None:
                    self._pin_version(root, query, snapshot, path, digest)
        record_source("catalog_platform_fetch" if fetched else "catalog_shared_hit")
        return rows

    @staticmethod
    def _rows(query, snapshot):
        rows = snapshot[query.rows_key]
        if query.rows_key == "rows" and "dataset" in query.expected:
            if len(rows) != 1 or rows[0]["id"] != query.expected["dataset"]:
                raise PlatformError("dataset detail is unavailable")
            return rows[0]
        return rows

    def probe_datasets(self, params):
        """One GET page only; no case, cache, history or Alpha mutation."""
        scope = SimulationSettings.scope(params)
        page = self.transport.json(
            self.transport.request(
                "GET", "/data-sets", params={**scope, "limit": 1, "offset": 0}
            )
        )
        if (
            not isinstance(page, dict)
            or type(page.get("count")) is not int
            or page["count"] < 0
            or not isinstance(page.get("results"), list)
            or len(page["results"]) > 1
            or (page["count"] > 0 and not page["results"])
        ):
            raise PlatformError("read-only dataset catalog response invalid")
        return {
            "scope": scope,
            "dataset_count": page["count"],
            "catalog_readable": True,
        }
