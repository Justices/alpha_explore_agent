"""Explicit catalog maintenance while no research owns account capacity."""

from alpha_research.progress import write_progress
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.catalog_error_codes import catalog_stage
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery


class CatalogMaintenanceService:
    def __init__(self, *, transport, snapshots, allocator, occupancy):
        self.transport = transport
        self.snapshots = snapshots
        self.allocator = allocator
        self.occupancy = occupancy

    def pull(self, command, params):
        with self.allocator.maintenance_lease(), self.snapshots.lease():
            if self.occupancy()["pending"]:
                raise PlatformError(
                    "unresolved platform occupancy blocks catalog refresh"
                )
            with catalog_stage("CATALOG_ACCOUNT_IDENTITY"):
                if self.snapshots.account_namespace() is None:
                    raise PlatformError(
                        "BRAIN account identity is required for catalog snapshots"
                    )
            query = CatalogQuery.create(command, params, self.transport.client.base_url)
            if command == "get_operators":
                with catalog_stage("CATALOG_REMOTE_OPERATORS"):
                    rows = self._operator_rows(
                        self.transport.json(
                            self.transport.request("GET", query.endpoint)
                        )
                    )
            elif command == "get_dataset_details":
                row = self.transport.json(self.transport.request("GET", query.endpoint))
                if not isinstance(row, dict) or row.get("id") != params["dataset_id"]:
                    raise PlatformError("dataset detail is unavailable")
                rows = [row]
            else:
                with catalog_stage("CATALOG_REMOTE_PAGINATION"):
                    rows = self.transport.paginate(query.endpoint, query.parameters)
            with catalog_stage("CATALOG_SNAPSHOT_WRITE"):
                self.snapshots.save(query, rows)
            write_progress(
                f"{query.label} · 快照已写入 · {len(rows)} 条 · {self.snapshots.path_for(query.relative)}"
            )
            return rows[0] if command == "get_dataset_details" else rows

    @staticmethod
    def _operator_rows(payload):
        rows = payload
        if isinstance(payload, dict):
            rows = (
                None
                if payload.get("error")
                else next(
                    (
                        payload[key]
                        for key in ("operators", "results", "data", "items")
                        if isinstance(payload.get(key), list)
                    ),
                    None,
                )
            )
        if (
            not isinstance(rows, list)
            or not rows
            or any(
                not isinstance(row, dict)
                or not isinstance(row.get("name"), str)
                or not row["name"].strip()
                for row in rows
            )
        ):
            raise PlatformError("platform operator catalog is unavailable")
        return [
            {**row, "scope": [row["scope"]]}
            if isinstance(row.get("scope"), str)
            else row
            for row in rows
        ]
