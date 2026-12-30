"""Project verified Regular readbacks without deriving eligibility or changing a budget."""

import json

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.simulation.members import verified_readback
from alpha_research.simulation.platform_cache import submission_key
from alpha_research.simulation.settings import to_platform_settings

MAX_HISTORY_ROWS = 8
MAX_HISTORY_BYTES = 16384
METRICS = frozenset({"sharpe", "fitness", "returns", "turnover", "drawdown", "margin"})


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def case_scope(batch):
    return {key: batch[key] for key in ("research_id", "case_id", "combination_id", "dataset_id",
                                        "region", "delay", "universe", "pool_id")}


def request_key(expression, settings):
    return submission_key({"type": "REGULAR", "regular": expression, "settings": to_platform_settings(settings)})


def _checks(detail):
    """Retain named exceptions from the immutable IS observation, never a later gate."""
    checks = (detail.get("is") or {}).get("checks")
    if not isinstance(checks, list) or not checks:
        return {"reported": False, "exceptions": [], "omitted": 0}
    exceptions = []
    for check in checks:
        name = check.get("name") if isinstance(check, dict) else None
        result = check.get("result") if isinstance(check, dict) else None
        if not isinstance(name, str) or not name.strip() or _size(name) > 128:
            name, result = None, "UNKNOWN"
        if result != "PASS":
            exceptions.append({"name": name, "result": result if result in ("FAIL", "PENDING", "WARNING")
                               else "UNKNOWN"})
    exceptions.sort(key=lambda item: item["result"] != "FAIL")
    return {"reported": True, "exceptions": exceptions[:8], "omitted": max(0, len(exceptions) - 8)}


def _observation(packet, member):
    index = member["member_no"] - 1
    original = packet["group"]["members"][index]
    variant = original["variant"]
    research = variant["research"]
    receipt = packet["readback"]
    if variant["expression"].strip() != original["payload"]["regular"].strip():
        raise TaskStorageError("GROUP_MEMBER_MISMATCH")
    row = {**member, "request_key": original["key_sha"], "fields": original["fields"],
           "metrics": receipt["members"][index]["metrics"], "checks": _checks(receipt["details"][index])}
    # Never turn the beginning of a long failure criterion into a different criterion.
    omitted = []
    for key, value in (("expression", variant["expression"]), ("hypothesis", research.get("idea")),
                       ("expected_behavior", research.get("expected_behavior")),
                       ("failure_criterion", research.get("failure_criterion"))):
        if isinstance(value, str) and value.strip() and _size(value) <= 2048:
            row[key] = value
        else:
            omitted.append(key)
    return {**row, "unavailable_or_oversize": omitted}


def attribution_context(batch, packet, part, objective):
    """The part is still the exact DB manifest. Only its members can supply evidence."""
    verified_readback(packet)
    group = packet["group"]
    if (packet["kind"] != "regular" or packet["research_id"] != batch["research_id"]
            or packet["batch_id"] != batch["batch_id"] or packet["group_key"] not in batch["groups"]
            or group["pool_id"] != batch["pool_id"] or group["dataset_id"] != batch["dataset_id"]
            or any(group["settings"][key] != batch[key] for key in ("region", "universe", "delay"))
            or part not in packet["parts"]):
        raise TaskStorageError("GROUP_MEMBER_MISMATCH")
    manifest = part["manifest"]
    return {"part": manifest, "objective": objective, "dataset_id": batch["dataset_id"],
            "settings": group["settings"], "sample": "IS", "receipt_sha256": packet["receipt_sha256"],
            "observations": [_observation(packet, member) for member in manifest["members"]]}


def _classifications(decision, observations):
    """Only complete one-to-one annotations can travel beyond their original part."""
    findings = decision.get("findings")
    if not isinstance(findings, list) or len(findings) != len(observations):
        return {}
    labels = {}
    for item in findings:
        if (not isinstance(item, dict) or not isinstance(item.get("alpha_id"), str)
                or not isinstance(item.get("reason"), str) or not item["reason"].strip()
                or item.get("classification") not in ("support", "refutation", "insufficient_evidence")):
            return {}
        labels[item["alpha_id"]] = item["classification"]
    return labels if set(labels) == {row["alpha_id"] for row in observations} else {}


def historical_rows(context, recorded):
    observations = context["observations"]
    labels = _classifications(recorded[0], observations) if recorded else {}
    for row in observations:
        label = labels.get(row["alpha_id"])
        if _focus(row) == "identify_evidence_gaps":
            label = None
        yield {**row, "readback_id": context["part"]["readback_id"], "receipt_sha256": context["receipt_sha256"],
               "attribution_call_id": recorded[1] if recorded else None, "model_interpretation": label}


def _focus(row):
    if row["unavailable_or_oversize"] or not row["metrics"].keys() & METRICS:
        return "identify_evidence_gaps"
    checks = row["checks"]
    if (not checks["reported"] or checks["omitted"]
            or any(check["result"] != "FAIL" for check in checks["exceptions"])):
        return "identify_evidence_gaps"
    if checks["exceptions"]:
        return "investigate_failed_checks"
    return "test_distinct_hypothesis"


def packet_feedback(history, core_fields, settings):
    """Freeze a bounded projection. The full request key set stays outside the model."""
    allowed = set(core_fields)
    relevant = [row for row in history["observations"] if row["fields"] and allowed.issuperset(row["fields"])]
    if not relevant:
        return None
    projection = {"batch_id": history["batch_id"], "sample": "IS", "qualification_authority": False,
                  "settings": history["settings"], "settings_changed": history["settings"] != settings,
                  "observations": [], "omitted": len(relevant)}
    selected = projection["observations"]
    for row in relevant:
        candidate = {**row, "research_focus": _focus(row)}
        if _size({**projection, "observations": [*selected, candidate]}) <= MAX_HISTORY_BYTES:
            selected.append(candidate)
            projection["omitted"] -= 1
        if len(selected) == MAX_HISTORY_ROWS:
            break
    return projection
