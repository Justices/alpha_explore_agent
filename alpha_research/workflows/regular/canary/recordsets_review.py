import math

import re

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
