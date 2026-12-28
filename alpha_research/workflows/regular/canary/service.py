from alpha_research.workflows.regular.settings_validation import _validate_test_period

DATASET = "analyst10"

FIELD = "analyst_revision_ratio_to_close_ebitda_q1"

EXPRESSION = f"rank({FIELD})"

SCOPE = {"instrument_type": "EQUITY", "region": "USA", "delay": 1, "universe": "TOP3000"}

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
