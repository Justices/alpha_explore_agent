"""Deterministic, cache-first catalog-backed field profiles.

Catalog facts are not diagnostic simulation measurements. Missing dimensions
remain UNKNOWN. This repository publishes no unverified platform observations.
"""
from datetime import datetime, timezone
import math
from pathlib import Path
import re

from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError

CONTRACT = "catalog_field_profile_v1"
DIMENSIONS = ("nominal_coverage", "nonzero_ratio", "update_cadence",
              "value_bounds", "sign_and_center", "distribution_shape")


def _ratio(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def catalog_profile(field):
    """Use only supplied metadata; do not interpret zero as missing."""
    result = {key: {"status": "UNKNOWN"} for key in DIMENSIONS}
    if _ratio(field.get("coverage")):
        result["nominal_coverage"] = {
            "status": "CATALOG_ONLY", "coverage": field["coverage"],
            "source_key": "coverage",
        }
        if _ratio(field.get("dateCoverage")):
            result["nominal_coverage"]["date_coverage"] = field["dateCoverage"]
    if _ratio(field.get("zeroFraction")):
        # Denominator semantics are not established by the key alone.
        result["nonzero_ratio"] = {"status": "PARTIAL",
                                   "zero_fraction": field["zeroFraction"],
                                   "source_key": "zeroFraction",
                                   "limit": "catalog denominator not independently verified"}
    if _text(field.get("updateFrequency")):
        result["update_cadence"] = {"status": "CATALOG_ONLY",
                                    "update_frequency": field["updateFrequency"]}
    if _text(field.get("units")):
        result["value_bounds"] = {"status": "PARTIAL", "units": field["units"]}
    # VECTOR metadata describes the source, not an adapted matrix.
    return {"field_id": field["id"], "storage_type": field["type"],
            "diagnostics": result,
            "publication_lag": field.get("publicationLag"),
            "distribution_flags": [], "operator_guidance": [],
            "source": "captured_field_catalog", "adapter": None}


def _component(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("unsafe field knowledge path component")
    return value


def _safe(path):
    return not any(FS.path(p).is_symlink() for p in (path, *path.parents))


class FieldProfileRepository:
    """Immutable content-addressed profiles beside the existing field catalog.

    Exact catalog facts are re-derived from the current admitted snapshot on
    every lookup. This is not a TTL or authority for measured observations.
    """
    def __init__(self, root, *, account_namespace, dataset_id, scope):
        if not isinstance(account_namespace, str) or not re.fullmatch(r"[0-9a-f]{64}", account_namespace):
            raise ValueError("verified account identity required")
        self.identity = {"contract": CONTRACT, "account_namespace": account_namespace,
                         "dataset_id": dataset_id, "scope": scope}
        self.root = (Path(root) / "data_fields" / _component(scope["region"])
                     / _component(str(scope["delay"])) / _component(scope["universe"])
                     / _component(dataset_id) / "profiles" / fingerprint_json(self.identity))

    def get_or_create(self, field, *, profile=None):
        profile = catalog_profile(field) if profile is None else profile
        record = {"identity": self.identity, "source_sha256": fingerprint_json(field),
                  "profile": profile}
        digest = fingerprint_json(record)
        directory = self.root / fingerprint_json(field["id"])
        path = directory / "versions" / (digest + ".json")
        if not _safe(path):
            raise ValueError("untrusted field profile path")
        if read_json(path) == record:
            return profile, digest, True
        try:
            with SingleWriterLock(directory / ".publish.lock"):
                if not _safe(path):
                    raise ValueError("untrusted field profile path")
                if read_json(path) == record:
                    return profile, digest, True
                if FS.path(path).exists():
                    raise ValueError("immutable field profile is damaged")
                atomic_write_json(path, record)
                latest = directory / "latest.json"
                if not _safe(latest):
                    raise ValueError("untrusted field profile index")
                atomic_write_json(latest, {"sha256": digest, "observed_at": datetime.now(timezone.utc).isoformat()})
        except WriterLockError:
            # A competing writer does not authorize any extra platform call.
            if read_json(path) == record:
                return profile, digest, True
            raise
        return profile, digest, False
