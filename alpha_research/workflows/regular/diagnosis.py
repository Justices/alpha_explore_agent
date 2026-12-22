import json

class DiagnosisError(RuntimeError):
    pass

CHECK_SIGNATURES = {
    "LOW_SHARPE": "S_SHARPE",
    "LOW_FITNESS": "S_FITNESS",
    "LOW_MARGIN": "S_MARGIN",
    "SELF_CORRELATION": "S_SC",
    "PROD_CORRELATION": "S_PC",
    "HIGH_TURNOVER": "S_TURNOVER_HI",
    "LOW_TURNOVER": "S_TURNOVER_LO",
    "CONCENTRATED_WEIGHT": "S_CONCENTRATED",
    "LOW_2Y_SHARPE": "S_2Y",
    "IS_LADDER_SHARPE": "S_LADDER",
    "LOW_GLB_AMER_SHARPE": "S_REGION",
    "LOW_GLB_APAC_SHARPE": "S_REGION",
    "LOW_GLB_EMEA_SHARPE": "S_REGION",
    "LOW_ASI_JPN_SHARPE": "S_REGION",
    "LOW_SUB_UNIVERSE_SHARPE": "S_SUBUNIV",
    "LOW_ROBUST_UNIVERSE_SHARPE": "S_ROBUST",
    "LOW_ROBUST_UNIVERSE_RETURNS": "S_ROBUST",
    "LOW_AFTER_COST_ILLIQUID_UNIVERSE_SHARPE": "S_AFTERCOST",
    "LOW_INVESTABILITY_CONSTRAINED_SHARPE": "S_INVEST",
    "LOW_RETURNS": "S_RETURNS",
}

def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))

def _signature_set(verdict, details, check_payload, region, config):
    failures = set(verdict.get("failures") or [])
    names = {item.split(":", 1)[1] for item in failures
             if item.startswith("ra:")}
    is_data = (details.get("is") or {}) if isinstance(details, dict) else {}
    check_rows = is_data.get("checks")
    if not isinstance(check_rows, list) and isinstance(check_payload, dict):
        check_rows = check_payload.get("checks")
    if isinstance(check_rows, dict):
        check_rows = check_rows.get("checks")
    for row in check_rows or []:
        if isinstance(row, dict) and str(row.get("result", "")).upper() == "FAIL":
            names.add(row.get("name"))

    signatures = set()
    gate_config = config.get("gate") or {}
    metric_names = {
        "sharpe": "S_SHARPE", "fitness": "S_FITNESS",
        "turnover": None, "two_year_sharpe": "S_2Y",
        "margin": "S_MARGIN", "local_self_correlation": "S_LOCAL_SC",
        "self_correlation": "S_SC", "prod_correlation": "S_PC",
    }
    for failure in failures:
        if failure.startswith("pairwise:"):
            signatures.add("S_PAIRWISE")
        if failure in metric_names and metric_names[failure]:
            signatures.add(metric_names[failure])
    for name in names:
        signature = CHECK_SIGNATURES.get(name)
        if signature:
            signatures.add(signature)
    if "turnover" in failures:
        turnover = is_data.get("turnover")
        try:
            signatures.add("S_TURNOVER_HI" if float(turnover) >
                           gate_config.get("turnover_max", 0.30)
                           else "S_TURNOVER_LO")
        except (TypeError, ValueError):
            pass

    sharpe = is_data.get("sharpe")
    try:
        main_sharpe_passed = (float(sharpe) >= gate_config.get("china_sharpe_min", 2.08)
                              if str(region or "").upper() == "CHN" else
                              float(sharpe) > gate_config.get("sharpe_min", 1.58))
    except (TypeError, ValueError):
        main_sharpe_passed = False
    if set(verdict.get("pending") or []).intersection(
            {"region_threshold_unavailable", "sharpe_unavailable"}):
        main_sharpe_passed = False
    if main_sharpe_passed and {"S_FITNESS", "S_2Y"} <= signatures:
        signatures.add("C_DECAY")
    if main_sharpe_passed and {"S_TURNOVER_HI", "S_AFTERCOST"} <= signatures:
        signatures.add("C_COST")
    if main_sharpe_passed and signatures.intersection({"S_SUBUNIV", "S_ROBUST"}):
        signatures.add("C_COVER")
    if {"S_LADDER", "S_2Y"} <= signatures:
        signatures.add("C_SINGLE_YEAR")
    order = ("S_SHARPE", "S_FITNESS", "S_TURNOVER_HI", "S_TURNOVER_LO",
             "S_CONCENTRATED", "S_2Y", "S_LADDER", "S_REGION", "S_SUBUNIV",
             "S_ROBUST", "S_AFTERCOST", "S_INVEST", "S_RETURNS",
             "C_DECAY", "C_COST", "C_COVER", "C_SINGLE_YEAR",
             "S_MARGIN", "S_LOCAL_SC", "S_SC", "S_PC", "S_PAIRWISE")
    return [item for item in order if item in signatures]
