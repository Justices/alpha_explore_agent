"""Associate persisted rows by member identity against the frozen and observed manifests."""

from alpha_research.domain.simulation_limits import GROUP_SIZE
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.simulation.platform_cache import observed_settings, submission_key


def readback_metrics(detail):
    names = {"maxWeight": "max_weight", "longCount": "long_count", "shortCount": "short_count"}
    for key in ("sharpe", "fitness", "turnover", "returns", "drawdown", "margin"):
        names[key] = key
    values = detail.get("is") or {}
    return {name: values[key] for key, name in names.items() if type(values.get(key)) in (float, int)}


def member_payload(packet, index, identity):
    """Allow an omitted Regular maxPosition only on corroborated OFF readback."""
    payload = packet["group"]["members"][index]["payload"]
    responses = packet["observation"].get("member_responses") or []
    if index >= len(responses):
        return payload
    member = responses[index]
    if member.get("status") != "COMPLETE" or member.get("alpha") != identity:
        raise ValueError("Simulation member identity mismatch")
    if "settings" not in member:
        return payload
    settings = member["settings"]
    if not isinstance(settings, dict):
        raise ValueError("Simulation member settings mismatch")
    expected = observed_settings(payload["settings"])
    if payload["type"] == "REGULAR" and "maxPosition" not in expected and "maxPosition" in settings:
        expected["maxPosition"] = "OFF"
    if submission_key(dict(payload, settings=observed_settings(settings))) != submission_key(dict(payload, settings=expected)):
        raise ValueError("Simulation member settings mismatch")
    return dict(payload, settings=expected)


def verify_definition(detail, identity, payload):
    """The transport, saved readbacks and tag verification compare the same definition."""
    if (not isinstance(detail, dict) or detail.get("id") != identity
            or detail.get("type") != payload["type"] or payload["type"] not in {"REGULAR", "SUPER"}):
        raise ValueError("Alpha readback identity mismatch")
    for key in (("regular",) if detail["type"] == "REGULAR" else ("selection", "combo")):
        code = detail.get(key)
        if isinstance(code, dict):
            code = code.get("code")
        if not isinstance(code, str) or code.strip() != payload[key].strip():
            raise ValueError("Alpha readback expression mismatch")
    if not isinstance(detail.get("settings"), dict):
        raise ValueError("Missing effective settings")
    verified = dict(payload, settings=observed_settings(detail["settings"]))
    if submission_key(verified) != submission_key(dict(payload, settings=observed_settings(payload["settings"]))):
        raise ValueError("Alpha readback settings mismatch")


def _verified_parts(packet, ordered):
    expected = []
    if packet["kind"] == "regular":
        readback = packet["readback_id"]
        for start in range(0, len(ordered), 4):
            number = start // 4 + 1
            members = [{k: row[k] for k in ("member_no", "result_id", "alpha_id")}
                       for row in ordered[start:start + 4]]
            expected.append(dict(part_no=number, position_key=f"attribution/{readback}/{number}",
                                 manifest=dict(readback_id=readback, part_no=number, members=members)))
    parts = sorted(packet["parts"], key=lambda part: part["part_no"])
    if (parts != expected or any(type(part["part_no"]) is not int or type(part["manifest"]["part_no"]) is not int
                                 or any(type(m["member_no"]) is not int for m in part["manifest"]["members"])
                                 for part in parts)):
        raise ValueError("Wrong attribution manifest")
    return parts


class MatchedGroup(dict):
    """A complete readback normalized by the group reader, including all attribution parts."""


def verified_readback(packet):
    if not isinstance(packet, MatchedGroup):
        raise TaskStorageError("GROUP_MEMBER_MISMATCH")
    return packet


def associate_results(packet):
    if packet["status"] != "READ_BACK":
        return packet
    try:
        members = packet["group"]["members"]
        rows = packet["results"]
        numbered = {row["member_no"]: row for row in rows if type(row["member_no"]) is int}
        readback, observed = packet["readback"], packet["observation"]
        count = packet["member_count"]
        if (type(count) is not int or not 1 <= count <= GROUP_SIZE
                or any(not packet[k] for k in ("unit_id", "attempt_id", "readback_id"))
                or observed["outcome"] != "COMPLETE" or observed["parent_status"] != "COMPLETE"
                or len(observed["alpha_ids"]) != count or len(observed["member_responses"]) != count
                or observed["location"] != packet["location"] or packet["attempt_status"] != "COMPLETE"
                or len(numbered) != count or len({r["result_id"] for r in rows}) != count
                or len({r["alpha_id"] for r in rows}) != count or len(rows) != count
                or len(members) != count or len(readback["details"]) != count
                or len(readback["members"]) != count or len(observed["members"]) != count
                or packet["group"]["batch_id"] != packet["batch_id"]
                or not packet["dispatch_id"] or not packet["group"]["dispatch_id"]
                or packet["group"]["dispatch_id"] != packet["dispatch_evidence"]["published"]
                or packet["dispatch_id"] != packet["dispatch_evidence"]["current"]
                or packet["group"]["group_key"] != packet["group_key"]
                or packet["group"]["kind"] != packet["kind"]
                or packet["group"]["branch_id"] != packet["branch_id"]):
            raise ValueError
        ordered = []
        for index, member in enumerate(members):
            number = index + 1
            row = numbered[number]
            detail, receipt = readback["details"][index], readback["members"][index]
            observed_member = observed["members"][index]
            if (not row["result_id"] or not row["alpha_id"]
                    or type(receipt["member_no"]) is not int or type(observed_member["member_no"]) is not int
                    or any(row[k] != packet[k] for k in ("readback_id", "unit_id", "attempt_id"))
                    or not (row["alpha_id"] == detail["id"] == receipt["alpha_id"] == observed["alpha_ids"][index])
                    or observed_member["status"] != "COMPLETE"
                    or receipt["metrics"] != readback_metrics(detail)
                    or any(type(v) not in (int, float) for v in receipt["metrics"].values())
                    or not (detail["type"] == receipt["alpha_type"] == member["payload"]["type"] == packet["effective_type"])
                    or not (number == receipt["member_no"] == observed_member["member_no"])
                    or not (row["key_sha"] == observed_member["key_sha"] == receipt["key_sha"]
                            == member["key_sha"] == submission_key(member["payload"]))):
                raise ValueError
            verify_definition(detail, row["alpha_id"], member_payload(packet, index, row["alpha_id"]))
            ordered.append(row)
        return MatchedGroup(packet, results=ordered, parts=_verified_parts(packet, ordered))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        raise TaskStorageError("GROUP_MEMBER_MISMATCH") from error
