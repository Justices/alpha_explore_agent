"""Versioned catalog preparation and refresh independent of research capacity."""

from alpha_research.progress import write_progress
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.catalog_error_codes import catalog_stage
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.integrations.brain.runtime.catalog_fetch import fetch_catalog


class CatalogMaintenanceService:
    def __init__(self, *, transport, snapshots, closing):
        self.transport = transport
        self.snapshots = snapshots
        self.closing = closing

    def pull(self, command, params):
        """Refresh latest metadata while preserving pinned and legacy versions."""
        return self._maintain(command, params, refresh=True)

    def prepare(self, command, params):
        """Reuse valid metadata or prepare it without reserving simulation slots."""
        return self._maintain(command, params, refresh=False)

    def _maintain(self, command, params, *, refresh):
        # This same lease protects case reads and simulation admission. Publishing
        # archives the prior bytes; it never rewrites pinned research references
        # or changes a possibly submitted simulation's occupancy.
        with self.snapshots.lease():
            if self.closing.is_set():
                raise PlatformError("shared runtime closing")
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
            rows = fetch_catalog(self.transport, query)
            with catalog_stage("CATALOG_SNAPSHOT_WRITE"):
                self.snapshots.save(query, rows)
            write_progress(
                f"{query.label} · 快照已写入 · {len(rows)} 条 · {self.snapshots.path_for(query.relative)}"
            )
            return rows[0] if command == "get_dataset_details" else rows
