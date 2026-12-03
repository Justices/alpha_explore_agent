"""Read admitted catalogs and live settings without refreshing research snapshots."""
from alpha_research.progress import write_progress
from alpha_research.state.store import atomic_write_json
from alpha_research.integrations.brain.catalog_error_codes import catalog_stage
from alpha_research.integrations.brain.common import PlatformError, ManualCatalogRequired
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.integrations.brain.runtime.settings import SimulationSettings


class CatalogReader:
    def __init__(self, *, transport, workspace, snapshots):
        self.transport = transport
        self.workspace = workspace
        self.snapshots = snapshots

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
        with catalog_stage("CATALOG_CASE"):
            root = None if self.workspace.binding is None else self.workspace.require_case()
        with catalog_stage("CATALOG_SCOPE"):
            query = CatalogQuery.create(command, params, self.transport.client.base_url)
        with catalog_stage("CATALOG_ACCOUNT_IDENTITY"):
            if self.snapshots.account_namespace() is None:
                raise PlatformError("BRAIN account identity is required for catalog snapshots")
        with catalog_stage("CATALOG_SNAPSHOT_READ"):
            path = self.snapshots.path_for(query.relative)
            snapshot, digest, reason = self.snapshots.cached(path, query.expected, query.rows_key)
        if snapshot is None:
            write_progress(f"{query.label} · {reason} · 请在工作台手动拉取")
            raise ManualCatalogRequired("manual catalog pull required")
        write_progress(f"{query.label} · 命中缓存 · {snapshot['metadata']['count']} 条 · {path}")
        if root is not None:
            with catalog_stage("CATALOG_REFERENCE_WRITE"):
                atomic_write_json(root / query.relative.with_suffix(".ref.json"),
                    {"snapshot_ref": str(path), "sha256": digest,
                     "fetched_at": snapshot["metadata"]["fetched_at"]})
        rows = snapshot[query.rows_key]
        if command == "get_dataset_details":
            if len(rows) != 1 or rows[0]["id"] != params["dataset_id"]:
                raise ManualCatalogRequired("manual dataset detail pull required")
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
