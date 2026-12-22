"""Offline interpretation of pinned analyst canary evidence. No execution capability."""
import re
import math
import json
import hashlib
from alpha_research.workflows.regular.canary.service import CanaryError, DATASET, FIELD, EXPRESSION, SCOPE
from alpha_research.expressions.validator import validate


RESEARCH_MATERIAL_GAIN = 0.05


def _semantic_group(record):
    facts = record["semantics"]
    field_id = record["field_id"]
    measure = facts["catalog_measure_clue"]
    direction = facts["directionality_clue"]
    if measure == "revision_count":
        return "COUNT_" + direction.upper()
    if measure == "revision_ratio":
        return ("RATIO_TO_CONSENSUS" if "to_consensus" in field_id
                else "OTHER_REVISION_RATIO")
    if "revision_value" in field_id:
        return "REVISION_VALUE_UNVERIFIED_UNITS"
    return "OTHER_UNVERIFIED_MEASURE"


def _candidate_fact(record, source_coverage):
    coverage = _coverage(record["catalog_facts"]["coverage"])
    if coverage is None:
        raise CanaryError("alternative coverage is not a finite catalog fraction")
    difference = round(coverage - source_coverage, 6)
    if difference != record["coverage_delta_vs_source"]:
        raise CanaryError("alternative coverage delta differs from verified field review")
    if record.get("ready_for_simulation") is not False:
        raise CanaryError("unexpected substitute simulation eligibility")
    if record.get("same_measure_as_source_observed") is not False:
        raise CanaryError("unexpected substitute semantic equivalence")
    expressions = record.get("candidate_expressions")
    if not isinstance(expressions, list) or len(expressions) != 2:
        raise CanaryError("alternative expression contract count changed")
    if any(e.get("simulation_authorized") is not False or
           e.get("substitution_approved") is not False for e in expressions):
        raise CanaryError("substitute expression unexpectedly authorized")
    return {
        "field_id": record["field_id"],
        "semantic_family_clue": _semantic_group(record),
        "description": record["description"],
        "catalog_coverage": coverage,
        "absolute_coverage_gain": difference,
        "gain_percentage_points": round(100 * difference, 4),
        "date_coverage": _coverage(record["catalog_facts"].get("date_coverage")),
        "zero_fraction": _coverage(record["catalog_facts"].get("zero_fraction")),
        "observed_q1": "q1" in record["semantics"].get("forecast_quarter_clues", []),
        "static_pass_count": sum(e["status"] == "STATIC_PASS" for e in expressions),
        "static_blocked_count": sum(e["status"] == "STATIC_BLOCKED" for e in expressions),
        "economic_equivalence_verified": False,
        "catalog_coverage_equivalent_to_alpha_coverage": False,
        "automatic_substitution_allowed": False,
        "simulation_authorized": False,
    }


def _semantic_facts(field_id, description):
    """Conservative human-readable clues; no automatic economic equivalence."""
    tokens = (field_id + " " + description).lower()
    if "ratio" in tokens:
        measure = "revision_ratio"
    elif "count" in tokens or field_id.endswith("_cnt"):
        measure = "revision_count"
    elif "score" in tokens:
        measure = "score"
    elif "flag" in tokens:
        measure = "flag"
    else:
        measure = "other_or_ambiguous"
    if "increase" in field_id or "upward" in tokens:
        direction = "upward_only"
    elif "decrease" in field_id or "downward" in tokens:
        direction = "downward_only"
    else:
        direction = "mixed_or_unspecified"
    horizons = tuple(h for h in ("q1", "q2", "q3", "q4")
                     if h in field_id.lower().split("_"))
    return {
        "catalog_measure_clue": measure,
        "directionality_clue": direction,
        "forecast_quarter_clues": list(horizons),
        "economic_semantic_equivalence_to_source": "UNVERIFIED",
        "requires_human_examination": True,
    }


def _static_expression(field_id, all_fields, operators, names, *,
                       smoothing=False):
    expression = (f"rank(ts_mean({field_id}, 10))" if smoothing
                  else f"rank({field_id})")
    catalog = {
        row["id"]: {
            "dataset": (row["dataset"].get("id") if isinstance(row.get("dataset"), dict)
                        else row.get("dataset")),
            "type": row.get("type"),
        }
        for row in all_fields
        if isinstance(row, dict) and isinstance(row.get("id"), str)
        and isinstance(row.get("dataset"), (dict, str))
    }
    result = validate(expression, DATASET, catalog, names,
                      operator_definitions=operators)
    accepted = (result.get("verdict") == "PASS"
                and not result.get("errors") and not result.get("warnings")
                and result.get("fields") == [field_id])
    return {
        "expression": expression,
        "status": "STATIC_PASS" if accepted else "STATIC_BLOCKED",
        "operator_count": result.get("operator_count"),
        "errors": result.get("errors", []),
        "warnings": result.get("warnings", []),
        "simulation_authorized": False,
        "substitution_approved": False,
    }


RECORDSETS = ("coverage", "coverage-by-sector", "turnover",
              "average-value-by-sector")


MAX_BYTES = 8 * 1024 * 1024


def _fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=True,
                         allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_BYTES:
        raise CanaryError("recordset JSON exceeds offline evidence size limit")
    return hashlib.sha256(encoded).hexdigest()


def _get(client, path):
    # Literal allowlist prevents arbitrary network requests and new endpoints.
    if (not isinstance(path, str)
            or re.fullmatch(r"/alphas/[A-Za-z0-9_-]{1,128}(?:/recordsets(?:/(?:coverage|coverage-by-sector|turnover|average-value-by-sector))?)?", path) is None):
        raise CanaryError("BRAIN read path is outside Canary GET allowlist")
    response = client.request("GET", path)
    status = getattr(response, "status_code", None)
    if status != 200:
        return {"status": "UNAVAILABLE", "http_status": (
            status if type(status) is int and 100 <= status <= 599 else None)}
    raw = getattr(response, "content", b"")
    if isinstance(raw, bytes) and len(raw) > MAX_BYTES:
        return {"status": "UNAVAILABLE", "reason": "PAYLOAD_TOO_LARGE"}
    try:
        data = response.json()
        _fingerprint(data)
    except (ValueError, TypeError, OverflowError):
        return {"status": "UNAVAILABLE", "reason": "INVALID_JSON"}
    except CanaryError:
        return {"status": "UNAVAILABLE", "reason": "PAYLOAD_TOO_LARGE"}
    if not isinstance(data, dict):
        return {"status": "UNAVAILABLE", "reason": "UNEXPECTED_SHAPE"}
    return {"status": "AVAILABLE", "data": data}


def _verify_alpha(details, alpha_id):
    if details.get("id") != alpha_id or details.get("type") != "REGULAR":
        raise CanaryError("BRAIN Alpha identity or type does not match pinned Canary")
    reg = details.get("regular")
    code = reg.get("code") if isinstance(reg, dict) else reg
    if code != EXPRESSION:
        raise CanaryError("BRAIN Alpha expression differs from pinned Canary")
    settings = details.get("settings")
    if not isinstance(settings, dict):
        raise CanaryError("BRAIN Alpha settings are absent")
    for actual_key, scope_key in (
            ("instrumentType", "instrument_type"), ("region", "region"),
            ("delay", "delay"), ("universe", "universe")):
        expected = SCOPE[scope_key]
        actual = settings.get(actual_key)
        if type(actual) is not type(expected) or actual != expected:
            raise CanaryError("BRAIN Alpha scope differs from pinned Canary")


def _listed(data):
    rows = data.get("results")
    count = data.get("count")
    if (type(count) is not int or count < 0
            or not isinstance(rows, list) or len(rows) != count
            or count > 100):
        raise CanaryError("BRAIN recordset index is invalid or incomplete")
    names = []
    for item in rows:
        name = item.get("name") if isinstance(item, dict) else None
        if (not isinstance(name, str)
                or re.fullmatch(r"[a-z0-9-]{1,64}", name) is None
                or name in names):
            raise CanaryError("BRAIN recordset index has invalid entries")
        names.append(name)
    return names


def _schema_rows(name, data):
    if not isinstance(data, dict):
        return {"status": "SCHEMA_UNRESOLVED", "reason": "RECORDSET_NOT_OBJECT"}
    schema = data.get("schema")
    rows = data.get("records")
    if (not isinstance(schema, dict) or schema.get("name") != name
            or not isinstance(schema.get("properties"), list)
            or not isinstance(rows, list) or len(rows) > 50000):
        return {"status": "SCHEMA_UNRESOLVED", "reason": "UNVERIFIED_SCHEMA_OR_ROWS"}
    properties = schema["properties"]
    if not properties or len(properties) > 128:
        return {"status": "SCHEMA_UNRESOLVED", "reason": "UNSUPPORTED_PROPERTY_COUNT"}
    names = []
    for col in properties:
        if (not isinstance(col, dict) or not isinstance(col.get("name"), str)
                or re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,127}", col["name"]) is None
                or col["name"] in names):
            return {"status": "SCHEMA_UNRESOLVED", "reason": "INVALID_COLUMNS"}
        names.append(col["name"])
    for row in rows:
        if not isinstance(row, list) or len(row) != len(names):
            return {"status": "SCHEMA_UNRESOLVED", "reason": "ROW_COLUMN_MISMATCH"}
    return {"status": "SCHEMA_VERIFIED", "columns": names,
            "properties": properties, "rows": rows}


def _numeric_series(name, recordset, metric):
    parsed = _schema_rows(name, recordset)
    if parsed["status"] != "SCHEMA_VERIFIED":
        return parsed
    names = parsed["columns"]
    if "date" not in names:
        return {"status": "SCHEMA_UNRESOLVED", "reason": "DATED_SERIES_NOT_VERIFIED"}
    if metric not in names:
        return {"status": "SCHEMA_UNRESOLVED", "reason": "METRIC_COLUMN_NOT_LISTED",
                "columns": names, "record_count": len(parsed["rows"])}
    idx = names.index(metric)
    dtype = parsed["properties"][idx].get("type")
    if dtype not in {"integer", "decimal", "amount", "percent", "permyriad"}:
        return {"status": "SCHEMA_UNRESOLVED", "reason": "UNSUPPORTED_METRIC_UNIT",
                "raw_schema_type": dtype}
    values = []
    for row in parsed["rows"]:
        value = row[idx]
        if value is None:
            continue
        if (type(value) not in (int, float)
                or not math.isfinite(value)
                or (name == "coverage" and value < 0)):
            return {"status": "SCHEMA_UNRESOLVED", "reason": "INVALID_METRIC_VALUE"}
        values.append(value)
    if not values:
        return {"status": "SCHEMA_UNRESOLVED", "reason": "NO_NUMERIC_OBSERVATIONS"}
    try:
        mean = math.fsum(values) / len(values)
    except OverflowError:
        return {"status": "SCHEMA_UNRESOLVED", "reason": "NUMERIC_OVERFLOW"}
    if not math.isfinite(mean):
        return {"status": "SCHEMA_UNRESOLVED", "reason": "NUMERIC_OVERFLOW"}
    return {
        "status": "NUMERIC_SERIES_REVIEWED",
        "metric_name": metric,
        "observations": len(values),
        "missing_observations": len(parsed["rows"]) - len(values),
        "minimum_raw": min(values),
        "mean_raw": round(mean, 8),
        "maximum_raw": max(values),
        "raw_schema_type": dtype,
        "unit_converted": False,
        "coverage_fraction_inferred": False,
        "source_field_coverage_inferred": False,
        "portfolio_weight_concentration_inferred": False,
    }


def _compare_alpha_settings(submitted, readback):
    """Compare BRAIN Alpha detail settings with the POST-locked request.

    BRAIN can omit testPeriod from /alphas/{id} even when the Simulation
    request contained it. Treat only that single omission (for the pinned
    zero-length period) as *not echoed*, not as proof of a matching value.
    Every other missing or different requested setting is a hard failure.
    """
    if not isinstance(submitted, dict) or not isinstance(readback, dict):
        raise CanaryError("Alpha detail settings do not match pre-registration: invalid shape")
    unexpected = []
    not_echoed = []
    normalized = []
    for key, expected in submitted.items():
        if key not in readback:
            if key == "testPeriod" and expected == "P0Y0M":
                not_echoed.append(key)
            else:
                unexpected.append(key)
            continue
        actual = readback[key]
        # Explicit zero-duration equivalents, not arbitrary period coercion.
        if key == "testPeriod" and expected == "P0Y0M" and actual in ("P0Y", "P0M", "P0D"):
            normalized.append(key)
            continue
        # bool and numeric values must not match by Python's True == 1 rule.
        if (type(expected) is bool or type(actual) is bool):
            equal = type(expected) is type(actual) and expected == actual
        else:
            equal = actual == expected
        if not equal:
            unexpected.append(key)
    if unexpected:
        # Only fixed contract key names are displayed; never dump Alpha
        # detail objects, account data, or original HTTP response bodies.
        raise CanaryError("Alpha detail settings do not match pre-registration; keys: " +
                          ", ".join(sorted(unexpected)))
    return {
        "status": "PARTIAL_READBACK" if not_echoed else
                  ("NORMALIZED_READBACK" if normalized else "EXACT_READBACK"),
        "not_echoed": sorted(not_echoed),
        "normalized": sorted(normalized),
        "echo_verified_fields": sorted(set(submitted) - set(not_echoed)),
        "submitted_settings_verified_by_receipt_and_fingerprint": True,
    }


def _coverage(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return float(value) if 0 <= value <= 1 else None


def _related_ebitda_revision_fields(rows, original_coverage):
    """Identify *possible*, never proven, same-source comparators."""
    candidates = []
    for row in rows:
        if not isinstance(row, dict) or row.get("id") == FIELD:
            continue
        owner = row.get("dataset")
        owner = owner.get("id") if isinstance(owner, dict) else owner
        if owner != DATASET or row.get("type") != "MATRIX":
            continue
        desc = row.get("description")
        if not isinstance(desc, str) or not desc.strip():
            continue
        identifier = row.get("id")
        if not isinstance(identifier, str):
            continue
        joined = (identifier + " " + desc).lower()
        if not ("ebitda" in joined and
                ("revision" in joined or "revisions" in joined)):
            continue
        cov = _coverage(row.get("coverage"))
        if cov is None:
            continue
        # No inference that fields have equivalent semantics, only a grounded
        # lexical match and a catalog-measured coverage difference.
        candidates.append({
            "id": identifier,
            "type": "MATRIX",
            "description": desc,
            "coverage": cov,
            "coverage_delta_vs_original": (
                round(cov - original_coverage, 6) if original_coverage is not None
                else None),
            "semantic_equivalence_verified": False,
            "static_expression_verified": False,
            "substitution_approved": False,
        })
    candidates.sort(key=lambda row: (-row["coverage"], row["id"]))
    return candidates[:12], len(candidates)

def review_alternative(record, source_coverage):
    fact = _candidate_fact(record, source_coverage)
    fact["material_coverage_gain"] = fact["absolute_coverage_gain"] >= RESEARCH_MATERIAL_GAIN
    fact["requires_manual_review"] = True
    return fact


def observe(client, alpha_id):
    endpoint = "/alphas/" + alpha_id
    details = _get(client, endpoint)
    if details["status"] != "AVAILABLE":
        raise CanaryError("Alpha detail is unavailable")
    _verify_alpha(details["data"], alpha_id)
    index = _get(client, endpoint + "/recordsets")
    listed = _listed(index["data"]) if index["status"] == "AVAILABLE" else []
    records = {key: _get(client, endpoint + "/recordsets/" + key) for key in RECORDSETS if key in listed}
    return {"details": details["data"], "index": index, "recordsets": records, "simulation_authorized": False}
