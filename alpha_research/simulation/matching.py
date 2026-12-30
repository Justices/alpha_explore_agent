"""Platform setting aliases and source Alpha expression extraction."""

SETTING_KEYS = {
    "instrument_type": "instrumentType",
    "unit_handling": "unitHandling",
    "nan_handling": "nanHandling",
    "test_period": "testPeriod",
    "max_trade": "maxTrade",
}


def extract_expression(alpha: dict):
    """Best-effort expression text from a get_user_alphas record."""
    reg = alpha.get("regular")
    if isinstance(reg, str):
        return reg
    if isinstance(reg, dict):
        return reg.get("code") or reg.get("expression")
    return alpha.get("expression") or alpha.get("code")
