"""Catalog preparation and refresh while no research owns account capacity."""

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
        """Explicit refresh; unresolved submissions prohibit every replacement."""
        return self._maintain(command, params, refresh=True)

    def prepare(self, command, params):
        """Reuse valid snapshots, or prepare missing/invalid catalogs before launch.

        Under unresolved occupancy no existing path may be replaced, including
        corrupt, stale or other-account snapshots. Admission stays excluded.
        Workbench preparation may call this automatically before task creation;
        active research reads remain local to their pinned snapshot evidence.
        """
        return self._maintain(command, params, refresh=False)

    def _maintain(self, command, params, *, refresh):
        with self.allocator.maintenance_lease(), self.snapshots.lease():
            pending = self.occupancy()["pending"]
            if pending and refresh:
                raise PlatformError(
                    "unresolved platform occupancy blocks catalog refresh"
                )
            with catalog_stage("CATALOG_ACCOUNT_IDENTITY"):
                if self.snapshots.account_namespace() is None:
                    raise PlatformError(
                        "BRAIN account identity is required for catalog snapshots"
                    )
            query = CatalogQuery.create(command, params, self.transport.client.base_url)
            if not refresh:
                path = self.snapshots.path_for(query.relative)
                snapshot, _, _ = self.snapshots.cached(path, query.expected, query.rows_key)
                if snapshot is not None:
                    rows = snapshot[query.rows_key]
                    if command != "get_dataset_details" or (
                        len(rows) == 1 and rows[0]["id"] == params["dataset_id"]
                    ):
                        write_progress(f"{query.label} · 复用已有有效快照 · {len(rows)} 条")
                        return rows[0] if command == "get_dataset_details" else rows
                if pending:
                    # stat(), rather than exists(), keeps unreadable paths from
                    # being mistaken for absent files on supported platforms.
                    try:
                        path.stat()
                    except FileNotFoundError:
                        pass
                    else:
                        raise PlatformError(
                            "unresolved platform occupancy blocks catalog replacement"
                        )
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
