"""Read-only reconciliation of one submitted request, in original member order."""

import re

from alpha_research.integrations.brain.common import PlatformError, SIMULATION_TERMINAL_FAILURES
from alpha_research.integrations.brain.runtime.evidence import simulation_path
from alpha_research.simulation.tags import research_tags
from alpha_research.simulation.platform_cache import observed_settings, submission_key


def _path(child):
    if isinstance(child, dict):
        child = child.get("location") or child.get("id")
    if isinstance(child, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", child):
        child = "/simulations/" + child
    return simulation_path(child)


def _read(transport, path):
    row = transport.json(transport.request("GET", path))
    if not isinstance(row, dict):
        raise PlatformError("Missing response object")
    return row


def observation(transport, packet):
    location = simulation_path(packet["location"])
    parent = _read(transport, location)
    status = parent.get("status")
    terminal = SIMULATION_TERMINAL_FAILURES | {"COMPLETE"}
    if status not in terminal:
        return None
    children = parent.get("children", [])
    count = packet["member_count"]
    if not isinstance(children, list) or len(children) != (0 if count == 1 else count):
        return None
    paths = [_path(child) for child in children]
    if len(set(paths)) != len(paths) or location in paths:
        raise PlatformError("Invalid child paths")
    rows = [_read(transport, path) for path in paths] or [parent]
    if any(row.get("status") not in terminal for row in rows):
        return None
    failed = status != "COMPLETE" or any(row["status"] != "COMPLETE" for row in rows)
    ids = [row.get("alpha") for row in rows]
    if not failed and (not all(_valid_id(item) for item in ids) or len(set(ids)) != count):
        return None
    members = [{"member_no": i, "key_sha": member["key_sha"], "location": path,
                "status": row["status"], "read_error": False}
               for i, (member, path, row) in enumerate(zip(
                   packet["group"]["members"], paths or [location], rows, strict=True), 1)]
    return {"outcome": "TERMINAL_FAILURE" if failed else "COMPLETE", "location": location,
            "parent_status": status, "children": paths, "members": members, "alpha_ids": ids,
            "parent_response": parent, "member_responses": rows}


def _valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", value)


def _alpha(transport, identity, payload):
    if not _valid_id(identity):
        raise PlatformError("Missing Alpha identity")
    row = _read(transport, "/alphas/" + identity)
    if row.get("id") != identity or row.get("type") != payload["type"]:
        raise PlatformError("Alpha readback identity mismatch")
    for key in (("regular",) if row["type"] == "REGULAR" else ("selection", "combo")):
        code = row.get(key)
        if isinstance(code, dict):
            code = code.get("code")
        if not isinstance(code, str) or code.strip() != payload[key].strip():
            raise PlatformError("Alpha readback expression mismatch")
    actual = row.get("settings")
    if not isinstance(actual, dict):
        raise PlatformError("Missing effective settings")
    verified = {**payload, "settings": observed_settings(actual)}
    if submission_key(verified) != submission_key({**payload, "settings": observed_settings(payload["settings"])}):
        raise PlatformError("Alpha readback settings mismatch")
    return row


def _metrics(detail):
    names = {"maxWeight": "max_weight", "longCount": "long_count", "shortCount": "short_count"}
    for key in ("sharpe", "fitness", "turnover", "returns", "drawdown", "margin"):
        names[key] = key
    values = detail.get("is") or {}
    return {name: values[key] for key, name in names.items() if type(values.get(key)) in (float, int)}


def readback(transport, packet):
    details, members = [], []
    for i, (identity, item) in enumerate(zip(packet["observation"]["alpha_ids"],
                                              packet["group"]["members"], strict=True), 1):
        detail = _alpha(transport, identity, item["payload"])
        details.append(detail)
        members.append({"member_no": i, "key_sha": item["key_sha"], "alpha_id": identity,
                        "alpha_type": detail["type"], "metrics": _metrics(detail)})
    return {"members": members, "details": details}


def verified_tags(transport, group, item, identity):
    payload = item["payload"]
    detail = _alpha(transport, identity, payload)
    tags = detail.get("tags")
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise PlatformError("Missing existing tags")
    desired = research_tags(group)
    if group["kind"] == "diagnostic":
        desired.append("DIAGNOSTIC_PROBE")
    elif any(isinstance(c, dict) and c.get("name") == "Power Pool Alpha"
             for c in detail.get("classifications") or []):
        desired.append("PowerPoolSelected")
    merged = tags + [tag for tag in desired if tag not in tags]
    if merged != tags:
        transport.request("PATCH", "/alphas/" + identity, json={"tags": merged}, retry_stop=lambda: True)
        tags = _alpha(transport, identity, payload).get("tags")
    if not isinstance(tags, list) or not set(merged).issubset(tags):
        raise PlatformError("Tag readback pending")
    return {"id": identity, "tags": tags, "requested": desired}
