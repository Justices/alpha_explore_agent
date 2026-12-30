"""Read complete platform metadata through the shared account transport."""

from alpha_research.integrations.brain.common import PlatformError


def fetch_catalog(transport, query):
    if query.rows_key == "operators":
        return operator_rows(transport.json(transport.request("GET", query.endpoint)))
    return transport.paginate(query.endpoint, query.parameters)


def operator_rows(payload):
    rows = payload
    if isinstance(payload, dict):
        rows = (None if payload.get("error") else next(
            (payload[key] for key in ("operators", "results", "data", "items")
             if isinstance(payload.get(key), list)), None,
        ))
    if isinstance(payload, dict) and isinstance(rows, list) and (
        payload.get("next") or payload.get("previous") or payload.get("partial") is True
        or payload.get("complete") is False
        or ("count" in payload and (type(payload["count"]) is not int or payload["count"] != len(rows)))
    ):
        raise PlatformError("platform operator catalog is incomplete")
    if (not isinstance(rows, list) or not rows or any(
        not isinstance(row, dict) or not isinstance(row.get("name"), str)
        or not row["name"].strip() for row in rows
    )):
        raise PlatformError("platform operator catalog is unavailable")
    return [
        {**row, "scope": [row["scope"]]} if isinstance(row.get("scope"), str) else row
        for row in rows
    ]
