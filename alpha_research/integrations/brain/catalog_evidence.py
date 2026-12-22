"""Project a verified PostgreSQL catalog into a Dataset membership view."""
from alpha_research.integrations.brain.common import PlatformError


def dataset_partition(snapshot, digest, source, scope, origin, *, retained):
    rows = snapshot["rows"]
    if len({row["id"] for row in rows}) != len(rows):
        raise PlatformError("duplicate Dataset in scope catalog")
    observed = snapshot["metadata"]["fetched_at"]
    return {"rows": sorted(rows, key=lambda row: row["id"]), "snapshot_sha256": digest,
            "scope": scope, "observed_at": observed, "cache_status": source,
            "evidence": {"kind": "dataset_scope_catalog",
                         "account_namespace": snapshot["metadata"]["account_namespace"],
                         "origin": origin, "scope": scope, "sha256": digest,
                         "retained": retained, "observed_at": observed}}
