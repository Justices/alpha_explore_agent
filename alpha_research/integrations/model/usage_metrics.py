"""Provider-aware advisory cache accounting; never changes budget totals."""


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _get(value, key):
    if isinstance(value, dict):
        return value.get(key)
    return getattr(value, key, None)


def cache_partition(total, *, hit=None, miss=None):
    if miss is not None and _count(miss) is None:
        return {}
    total, hit, miss = _count(total), _count(hit), _count(miss)
    if total is None or hit is None or hit > total:
        return {}
    if miss is not None and hit + miss != total:
        return {}
    return {"cached_input_tokens": hit, "uncached_input_tokens": total - hit}


def sdk_cache_metrics(usage):
    total = _get(usage, "prompt_tokens")
    hit = _get(usage, "prompt_cache_hit_tokens")
    miss = _get(usage, "prompt_cache_miss_tokens")
    detail = _get(_get(usage, "prompt_tokens_details"), "cached_tokens")
    if hit is not None and detail is not None and hit != detail:
        return {}
    return cache_partition(total, hit=hit if hit is not None else detail, miss=miss)


def receipt_cache_metrics(usage, *, provider):
    if not isinstance(usage, dict):
        return {}
    if provider == "openai_sdk":
        return cache_partition(usage.get("prompt_tokens"),
                               hit=usage.get("cached_input_tokens"),
                               miss=usage.get("uncached_input_tokens"))
    if provider == "codex_cli" and "codex_usage" not in usage:
        return cache_partition(usage.get("input_tokens"), hit=usage.get("cached_input_tokens"))
    # Persistent Codex input/output are reconciled cumulative deltas. Do not
    # assume cached counter semantics, or conflate Claude cache reads/writes.
    return {}
