def summarize(records) -> dict:
    """Aggregate batch records. token stays None (未统计） unless at
    least one record actually carries a measured value."""
    tokens = [r["token"] for r in records if r.get("token") is not None]
    return {
        "batches": len(records),
        "simulations": sum(r.get("simulations", 0) for r in records),
        "duration_s": sum(r.get("duration_s", 0) for r in records),
        "retrievals": sum(r.get("retrievals", 0) for r in records),
        "fallbacks": sum(r.get("fallbacks", 0) for r in records),
        "token": sum(tokens) if tokens else None,
    }
