"""Complete platform comparator discovery; never interprets gaps as an empty pool."""

def discover_pairwise_contenders(gateway, alpha_id, details):
    """Build a complete same-region OS comparator set for single-Alpha runs."""
    settings = details.get("settings") if isinstance(details, dict) else None
    region = settings.get("region") if isinstance(settings, dict) else None
    if not isinstance(region, str) or not region:
        raise ValueError("pairwise comparator Region is unavailable")
    delay = settings.get("delay") if isinstance(settings, dict) else None
    rows, offset, page_size = [], 0, 100
    while True:
        page = gateway.call("get_user_alphas", stage="OS",
                                 limit=page_size, offset=offset)
        if not isinstance(page, dict) or not isinstance(page.get("results"), list):
            raise ValueError("pairwise comparator pool is unreadable")
        batch = page["results"]
        rows.extend(batch)
        offset += len(batch)
        count = page.get("count")
        if isinstance(count, int) and offset >= count:
            break
        if not batch:
            if isinstance(count, int) and offset < count:
                raise ValueError("pairwise comparator pool is incomplete")
            break
        if len(batch) < page_size and count is None:
            break
        if offset >= 100000:
            raise ValueError("pairwise comparator pool exceeds safety limit")
    ids = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise ValueError("pairwise comparator row is unreadable")
        if str(row.get("status") or "").upper() != "ACTIVE":
            continue
        other = row.get("settings")
        if not isinstance(other, dict) or not isinstance(other.get("region"), str):
            raise ValueError("pairwise comparator settings are unavailable")
        if other["region"].upper() != region.upper():
            continue
        if delay is not None and other.get("delay") != delay:
            continue
        classifications = row.get("classifications")
        if (not isinstance(classifications, list) or any(
                not isinstance(item, dict) or not isinstance(item.get("name"), str)
                for item in classifications)):
            raise ValueError("pairwise comparator classifications are unavailable")
        if any(item["name"] == "Power Pool Alpha" for item in classifications):
            continue
        if row["id"] != alpha_id:
            ids.append(row["id"])
    return sorted(set(ids))

