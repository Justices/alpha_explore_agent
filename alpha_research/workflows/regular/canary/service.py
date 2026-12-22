from alpha_research.expressions.validator import regular_operator_names, validate

from alpha_research.workflows.regular.settings_validation import _validate_test_period

DATASET = "analyst10"

FIELD = "analyst_revision_ratio_to_close_ebitda_q1"

EXPRESSION = f"rank({FIELD})"

SCOPE = {"instrument_type": "EQUITY", "region": "USA", "delay": 1, "universe": "TOP3000"}

RESEARCH = {
    "idea": "Positive EBITDA estimate revisions may precede price adjustment.",
    "data_rationale": "analyst10 SmartEstimate measures analyst earnings expectation updates.",
    "operator_rationale": "rank standardizes revision signals across the current equity cross-section.",
    "field_relationship": "One verified MATRIX field, no combined data sources or field arithmetic.",
    "settings_rationale": "Explicit scope and effective settings verified against live BRAIN choices.",
    "expected_behavior": "Stocks with stronger positive revisions may earn higher future relative returns.",
    "failure_criterion": "No reliable risk-adjusted return, excessive turnover or insufficient coverage.",
}

class CanaryError(RuntimeError):
    pass

def _effective_settings(options):
    rows = options.get("instrument_options") if isinstance(options, dict) else None
    schema = options.get("simulation_settings_schema") if isinstance(options, dict) else None
    if not isinstance(rows, list) or not isinstance(schema, dict):
        raise CanaryError("live settings metadata unavailable")
    matched = [r for r in rows if isinstance(r, dict)
               and r.get("InstrumentType") == "EQUITY"
               and r.get("Region") == "USA" and r.get("Delay") == 1
               and "TOP3000" in (r.get("Universe") or [])]
    if len(matched) != 1 or "INDUSTRY" not in (matched[0].get("Neutralization") or []):
        raise CanaryError("INDUSTRY neutralization is not live-verified for this scope")
    for key, value in (("decay", 4), ("truncation", 0.08)):
        rule = schema.get(key)
        if (not isinstance(rule, dict)
                or type(rule.get("minValue")) not in (int, float)
                or type(rule.get("maxValue")) not in (int, float)
                or not rule["minValue"] <= value <= rule["maxValue"]):
            raise CanaryError("live setting unsupported: " + key)
    for key, expected in (
            ("pasteurization", "ON"), ("unitHandling", "VERIFY"),
            ("nanHandling", "OFF"), ("maxTrade", "OFF")):
        rule = schema.get(key)
        options = rule.get("choices") if isinstance(rule, dict) else None
        choices = {item.get("value") for item in options if isinstance(item, dict)} if isinstance(options, list) else set()
        if expected not in choices:
            raise CanaryError("live setting unsupported: " + key)
    try:
        _validate_test_period("P0Y0M", schema.get("testPeriod"))
    except ValueError as exc:
        raise CanaryError("live testPeriod does not admit P0Y0M") from exc
    return {**SCOPE, "neutralization": "INDUSTRY", "decay": 4,
            "truncation": 0.08, "pasteurization": "ON",
            "unit_handling": "VERIFY", "nan_handling": "OFF",
            "language": "FASTEXPR", "visualization": False,
            "test_period": "P0Y0M", "max_trade": "OFF"}

def _verify_catalogs(fields, operators):
    if not isinstance(fields, list) or not isinstance(operators, list):
        raise CanaryError("complete field/operator catalogs are missing")
    catalog = {}
    for row in fields:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise CanaryError("field catalog contains invalid records")
        owner = row.get("dataset")
        owner = owner.get("id") if isinstance(owner, dict) else owner
        if (owner == DATASET and row.get("type") in {"MATRIX", "VECTOR"}
                and isinstance(row.get("description"), str) and row["description"]):
            catalog[row["id"]] = {"type": row["type"], "dataset": owner}
    regular = regular_operator_names(operators)
    result = validate(EXPRESSION, DATASET, catalog, regular,
                      operator_definitions=operators)
    if (FIELD not in catalog or catalog[FIELD]["type"] != "MATRIX"
            or result.get("verdict") != "PASS" or result.get("errors")
            or result.get("warnings") or result.get("operator_count") != 1
            or result.get("fields") != [FIELD]):
        raise CanaryError("expression is not supported by the full live catalogs")
    return {"field_count": len(fields), "regular_operator_count": len(regular)}

def _variant():
    return {"name": "canary_analyst_revision_ebitda_q1",
            "expression": EXPRESSION, "dataset": DATASET,
            "research": dict(RESEARCH)}
