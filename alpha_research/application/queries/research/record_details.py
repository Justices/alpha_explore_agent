def metric_snapshot(details):
    block = details.get("is") if isinstance(details.get("is"), dict) else {}
    keys = ("sharpe", "fitness", "turnover", "returns", "drawdown", "margin", "weight")
    return {
        key: block[key]
        for key in keys
        if isinstance(block.get(key), (int, float)) and not isinstance(block[key], bool)
    }
