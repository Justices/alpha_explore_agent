"""Read-only reconciliation of one submitted request, in original member order."""

import re

from alpha_research.domain.simulation_limits import SIMULATION_TERMINAL_FAILURES
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.retry import retry_seconds
from alpha_research.integrations.brain.runtime.evidence import simulation_path
from alpha_research.simulation.tags import research_tags
from alpha_research.simulation.members import member_payload, readback_metrics, verify_definition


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


def _poll(transport, path):
    """Only simulation status reads may return an empty body or a retry hint."""
    response = transport.read(path, retry_advice=True)
    advice = getattr(response, "headers", {}).get("Retry-After")
    delay = retry_seconds(advice, default=2.0)
    wait = max(0.1, delay)
    empty_allowed = response.status_code in (202, 204) or advice is not None
    if response.status_code in (429, 503) or (empty_allowed and getattr(response, "content", None) == b""):
        return None, wait
    try:
        row = transport.json(response)
    except PlatformError:
        if empty_allowed:
            return None, wait
        raise
    if row is None and empty_allowed:
        return None, wait
    if not isinstance(row, dict):
        raise PlatformError("Missing simulation status object")
    status = row.get("status")
    if status is not None and not isinstance(status, str):
        raise PlatformError("Malformed simulation status")
    terminal = status == "COMPLETE" or status in SIMULATION_TERMINAL_FAILURES
    return row, None if terminal and (advice is None or delay <= 0) else wait


def _child_paths(children, location, failed):
    paths = []
    for child in children:
        try:
            paths.append(_path(child))
        except (ValueError, PlatformError):
            paths.append(None)
    invalid = {location, None} | {path for path in paths if paths.count(path) > 1}
    if not failed and invalid.intersection(paths):
        raise PlatformError("Invalid child paths")
    return [None if path in invalid else path for path in paths]


def _children(transport, packet, parent, location, retain, wait):
    """Checkpoint a failed parent before another read can interrupt the diagnosis."""
    expected = packet["group"]["members"]
    entries = [dict(member_no=n, key_sha=m["key_sha"], location=None, response=None, read_error="NOT_READ")
               for n, m in enumerate(expected, 1)]
    failed = parent["status"] in SIMULATION_TERMINAL_FAILURES
    previous = packet.get("pending_diagnostic")

    def checkpoint():
        if not failed:
            return
        # An identical prefix of a repeated poll adds no information. Keep the
        # previous child observations until a change is actually observed.
        if previous and previous["parent_response"] == parent and all(
            entry["read_error"] == "NOT_READ" or entry == prior
            for entry, prior in zip(entries, previous["children"], strict=True)
        ):
            return
        missing = [e["member_no"] for e in entries if e["read_error"]]
        if missing:
            retain(dict(location=location, parent_response=parent, children=[dict(e) for e in entries],
                        missing_members=missing))

    checkpoint()
    if wait is not None:
        return [], wait
    children = parent.get("children")
    if not isinstance(children, list) or len(children) != len(entries):
        return [], 2.0
    paths = _child_paths(children, location, failed)
    delays = []
    for entry, path in zip(entries, paths, strict=True):
        if path is None:
            entry["read_error"] = "INVALID_SIMULATION_LOCATION"
            delays.append(2.0)
            checkpoint()
            continue
        entry["location"] = path
        try:
            row, wait = _poll(transport, path)
        except PlatformError:
            if not failed:
                raise
            entry["read_error"] = "SIMULATION_DIAGNOSTIC_UNAVAILABLE"
            delays.append(2.0)
        else:
            entry.update(response=row, read_error="PENDING" if wait is not None else None)
            if wait is not None:
                delays.append(wait)
            if row and row.get("status") in SIMULATION_TERMINAL_FAILURES:
                failed = True
        checkpoint()
    return entries, max(delays, default=None)


def observation(transport, packet, *, retain):
    location = simulation_path(packet["location"])
    parent, wait = _poll(transport, location)
    count = packet["member_count"]
    if wait is not None and (count == 1 or not parent or parent.get("status") not in SIMULATION_TERMINAL_FAILURES):
        return None, wait
    status = parent["status"]
    if count == 1:
        if parent.get("children", []) != []:
            return None, 2.0
        paths, rows = [], [parent]
    else:
        children, wait = _children(transport, packet, parent, location, retain, wait)
        if wait is not None:
            return None, wait
        paths = [child["location"] for child in children]
        rows = [child["response"] for child in children]
    failed = status != "COMPLETE" or any(row["status"] != "COMPLETE" for row in rows)
    ids = [row.get("alpha") for row in rows]
    if not failed and (not all(_valid_id(item) for item in ids) or len(set(ids)) != count):
        return None, 2.0
    members = [{"member_no": i, "key_sha": member["key_sha"], "location": path,
                "status": row["status"], "read_error": False}
               for i, (member, path, row) in enumerate(zip(
                   packet["group"]["members"], paths or [location], rows, strict=True), 1)]
    terminal = {"outcome": "TERMINAL_FAILURE" if failed else "COMPLETE", "location": location,
                "parent_status": status, "children": paths, "members": members, "alpha_ids": ids,
                "parent_response": parent, "member_responses": rows}
    return terminal, None


def _valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", value)


def _member_payload(packet, index, identity):
    try:
        return member_payload(packet, index, identity)
    except (KeyError, ValueError, TypeError) as error:
        raise PlatformError(str(error)) from error


def _alpha(transport, identity, payload, *, response=None):
    if not _valid_id(identity):
        raise PlatformError("Missing Alpha identity")
    row = _read(transport, "/alphas/" + identity) if response is None else transport.json(response)
    try:
        verify_definition(row, identity, payload)
    except (KeyError, ValueError, TypeError) as error:
        raise PlatformError(str(error)) from error
    return row


def readback(transport, packet):
    details, members = [], []
    for i, (identity, item) in enumerate(zip(packet["observation"]["alpha_ids"],
                                              packet["group"]["members"], strict=True), 1):
        detail = _alpha(transport, identity, _member_payload(packet, i - 1, identity))
        details.append(detail)
        members.append({"member_no": i, "key_sha": item["key_sha"], "alpha_id": identity,
                        "alpha_type": detail["type"], "metrics": readback_metrics(detail)})
    return {"members": members, "details": details}


def verified_tags(transport, packet, index, *, begin):
    group = packet["group"]
    identity = packet["results"][index]["alpha_id"]
    payload = _member_payload(packet, index, identity)
    path = "/alphas/" + identity
    response = transport.read(path)
    detail = _alpha(transport, identity, payload, response=response)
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
    original = packet["results"][index].get("tag_attempt")
    if original:
        if not set(original["merged"]).issubset(tags):
            raise PlatformError("Tag update remains unconfirmed")
    elif merged != tags:
        version = transport.tag_precondition(response)
        if not version:
            raise PlatformError("Safe tag merge requires verified conditional update support")
        ticket = begin(dict(id=identity, member_no=index + 1, before=tags, requested=desired,
                            merged=merged, readback_id=packet["readback_id"], version=version))
        if not ticket["new_attempt"]:
            raise PlatformError("Reconcile the existing tag update")
        transport.append_tags(path, merged, version, ticket["attempt_id"])
        tags = _alpha(transport, identity, payload).get("tags")
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags) or not set(merged).issubset(tags):
        raise PlatformError("Tag readback pending")
    return {"id": identity, "tags": tags, "requested": desired, "member_no": index + 1,
            "readback_id": packet["readback_id"]}
