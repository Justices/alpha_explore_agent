"""Canonical diagnostic conditions and read-only coverage of a single field."""
import math

from alpha_research.state.fingerprint import fingerprint_json


def _mask(x, condition):
    return f"if_else(is_nan({x}), nan, if_else({condition}, 1, -1))"


def templates(field, operators):
    field_id = field["id"]
    adapter = None
    if field["type"] == "VECTOR":
        if "vec_avg" not in operators:
            return []
        adapter = "vec_avg"
    elif field["type"] != "MATRIX":
        return []
    x = f"{adapter}({field_id})" if adapter else field_id
    rows = [("nominal_coverage", "nonnull", f"if_else(is_nan({x}), nan, 1)"),
            ("nonzero_ratio", "nonzero", _mask(x, f"{x} != 0"))]
    for window in (5, 21, 66):
        value = f"days_from_last_change({x})"
        rows.append(("update_cadence", window, _mask(value, f"{value} < {window}")))
    for threshold in (1, 10, 100):
        rows.append(("value_bounds", threshold, _mask(x, f"abs({x}) > {threshold}")))
    rows.extend([("sign_and_center", "positive", _mask(x, f"{x} > 0")),
                 ("sign_and_center", "negative", _mask(x, f"{x} < 0")),
                 ("sign_and_center", "mean66_positive", _mask(f"ts_mean({x}, 66)", f"ts_mean({x}, 66) > 0")),
                 ("distribution_shape", "zscore_tail3", _mask(f"zscore({x})", f"abs(zscore({x})) > 3"))])
    return [{"field_id": field_id, "dimension": dimension, "parameter": parameter,
             "adapter": adapter, "expression": expr} for dimension, parameter, expr in rows]


def has_coverage(field):
    value = field.get("coverage")
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1


def target_key(account, scope, dataset, field):
    return fingerprint_json({
        "account": account, "scope": {k: scope[k] for k in ("region", "delay", "universe")},
        "dataset": dataset, "definition": fingerprint_json(field),
    })


def condition_key(target, probe):
    return fingerprint_json([target, probe["dimension"], probe["parameter"],
                             probe["adapter"], probe["expression"]])


def _counts_available(row):
    counts = row.get("counts")
    return (row.get("status") in ("PARTIAL", "OBSERVED", "VERIFIED")
            and isinstance(counts, dict) and all(
                type(counts.get(k)) in (int, float) and math.isfinite(counts[k]) and counts[k] >= 0
                for k in ("long_count", "short_count")))


def diagnostic_progress(account, scope, dataset, field, diagnostics, *, availability=None):
    """Count conditions, not parameters seen or tasks exited. Projection grants no execution rights."""
    target = target_key(account, scope, dataset, field) if account else None
    measured = catalog = blocked = 0
    missing, incomplete, dimensions, conditions = [], set(), set(), []
    # The nominal template set is independent of the current operator catalogue.
    # The worker must still check availability and validate every concrete expression.
    for probe in templates(field, {"vec_avg"}):
        name, parameter = probe["dimension"], probe["parameter"]
        dimensions.add(name)
        part = diagnostics.get(name) or {}
        rows = [row for row in part.get("observations") or []
                if row.get("parameter") == parameter and row.get("adapter") == probe["adapter"]]
        key = condition_key(target, probe) if target else None
        decision = (availability or {}).get(key, {})
        reason = decision.get("current_reason", "MISSING_PLAN_EVIDENCE")
        can_preview = False
        if any(_counts_available(row) and row.get("fresh", True)
               and (availability is None or (decision.get("reusable") and
                    row.get("condition_sha") == decision.get("condition_sha"))) for row in rows):
            measured += 1
            reason = "MEASURED"
        elif name == "nominal_coverage" and has_coverage(field):
            catalog += 1
            reason = "CATALOG_ONLY"
        else:
            incomplete.add(name)
            reasons = set(part.get("unmeasured_reasons") or [])
            if availability is not None:
                can_preview = reason == "MISSING" and decision.get("reusable") is False
            else:
                can_preview = not rows and not reasons.intersection({
                    "CLAIM_PENDING", "DUPLICATE_UNRESOLVED", "UNSUPPORTED", "PREVIOUSLY_TESTED", "NOT_REQUESTED"})
            if can_preview:
                missing.append({"dimension": name, "parameter": parameter, "key": key})
            else:
                blocked += 1
        if availability is not None:
            conditions.append({"key": key, "dimension": name, "parameter": parameter,
                               "current_reason": reason, "reusable": decision.get("reusable", False),
                               "condition_sha": decision.get("condition_sha"),
                               "original_status": rows[0].get("status") if rows else None,
                               "original_fresh": rows[0].get("fresh") if rows else None})
    total = measured + catalog + blocked + len(missing)
    if not total:
        status = "UNSUPPORTED"
    elif missing or blocked:
        status = "INCOMPLETE"
    else:
        status = "COMPLETE"
    eligible = (target and scope.get("delay") == 1 and isinstance(field.get("description"), str)
                and field["description"].strip() and missing)
    return {"status": status, "total": total, "measured": measured, "catalog": catalog,
            "complete_dimensions": len(dimensions - incomplete), "blocked": blocked,
            "conditions": conditions, "missing": missing, "target_sha256": target if eligible else None}
