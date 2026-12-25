"""Complete platform comparator discovery; never interprets gaps as an empty pool."""


def native_comparator_ids(rows, alpha_id, details):
    if not isinstance(rows, list):
        raise ValueError("pairwise comparator pool is unreadable")
    settings = details.get("settings") if isinstance(details, dict) else None
    region = settings.get("region") if isinstance(settings, dict) else None
    if not isinstance(region, str) or not region:
        raise ValueError("pairwise comparator Region is unavailable")
    delay = settings.get("delay")
    if type(delay) is not int:
        raise ValueError("pairwise comparator Delay is unavailable")
    ids = []
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip()
                or not isinstance(row.get("status"), str) or not row["status"].strip()):
            raise ValueError("pairwise comparator row is unreadable")
        if row["status"].upper() != "ACTIVE" or row["id"] == alpha_id:
            continue
        other = row.get("settings")
        if not isinstance(other, dict) or not isinstance(other.get("region"), str) or not other["region"].strip():
            raise ValueError("pairwise comparator settings are unavailable")
        if other["region"].upper() != region.upper():
            continue
        if type(other.get("delay")) is not int:
            raise ValueError("pairwise comparator Delay is unavailable")
        if other["delay"] != delay:
            continue
        classifications = row.get("classifications")
        if (not isinstance(classifications, list) or any(
                not isinstance(item, dict) or not isinstance(item.get("name"), str)
                for item in classifications)):
            raise ValueError("pairwise comparator classifications are unavailable")
        if any(item["name"] == "Power Pool Alpha" for item in classifications):
            continue
        ids.append(row["id"])
    return sorted(set(ids))
