"""Read and optionally retain canonical catalog evidence through its existing owner."""
from alpha_research.integrations.brain.common import PlatformError


class ExactCatalogEvidence:
    def __init__(self, repository, maintenance):
        self.repository = repository
        self.maintenance = maintenance

    def read(self, command, params, query, *, refresh=False, pinned=None, retain=False):
        repository = self.repository
        path = repository.path_for(query.relative)
        # Maintenance itself owns the shared catalog lease. Do not nest it.
        with repository.lease():
            snapshot, digest, _ = repository.cached(path, query.expected, query.rows_key)
        source = "research_snapshot"
        if snapshot is None or refresh:
            if pinned is not None:
                raise ValueError("字段目录快照已失效，请从首页重新查询")
            maintain = self.maintenance
            if refresh:
                maintain.pull(command, params)
            else:
                maintain.prepare(command, params)
            source = "catalog_prepared"
            with repository.lease():
                snapshot, digest, _ = repository.cached(path, query.expected, query.rows_key)
        if snapshot is None or digest is None:
            raise PlatformError("field catalog snapshot unavailable")
        if pinned is not None and pinned != digest:
            raise ValueError("字段目录快照已变化，请从首页重新查询")
        if retain:
            # Recheck under the same lease before retaining the exact bytes.
            with repository.lease():
                current, measured, _ = repository.cached(path, query.expected, query.rows_key)
                if current is None or measured != digest:
                    raise PlatformError("catalog evidence changed before publication")
                _, archived = repository.archive(path)
                if archived != digest:
                    raise PlatformError("catalog evidence archive mismatch")
        return snapshot, digest, source
