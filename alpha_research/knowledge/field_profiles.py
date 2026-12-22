"""Deterministic, cache-first catalog-backed field profiles.

Catalog facts are not diagnostic simulation measurements. Missing dimensions
remain UNKNOWN. This repository publishes no unverified platform observations.
"""
import math

from alpha_research.domain.text import nonempty_text as _text

CONTRACT = "catalog_field_profile_v1"
DIMENSIONS = ("nominal_coverage", "nonzero_ratio", "update_cadence",
              "value_bounds", "sign_and_center", "distribution_shape")


def _ratio(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1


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
