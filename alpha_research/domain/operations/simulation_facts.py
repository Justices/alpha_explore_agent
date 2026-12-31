"""Original group, member and request identities shared by simulation and recovery."""

from datetime import datetime

from .batch_facts import charged_expressions
from .common import Facts, digest, require


def latest_attempt(db: Facts, unit):
    attempts = db.rows("submission_attempt", unit_id=unit["unit_id"])
    return max(attempts, key=lambda row: row["attempt_no"], default=None)


def unit_packet(db: Facts, unit):
    return packet_from_attempt(unit, latest_attempt(db, unit) or {})


def packet_from_attempt(unit, last):
    return {
        **{key: unit[key] for key in (
            "unit_id", "research_id", "batch_id", "dispatch_id", "group_key", "kind", "group_sha",
            "intent_id", "request_sha", "status", "reason", "charged_at", "revision", "member_count", "readback_id",
        )},
        **{key: last.get(key) for key in ("attempt_id", "attempt_no", "marker_id", "ack_at")},
        "attempt_status": last.get("status"), "location": last.get("location_path"),
    }


def unit_group(db: Facts, unit):
    evidence = db.require("research_evidence", project_id=db.project_id, owner_kind="unit",
                          owner_id=unit["unit_id"], kind="simulation_inputs", bytes_sha=unit["group_sha"],
                          usage_key="group")
    return db.doc(evidence["evidence_id"])


def owned_unit(db: Facts, ref):
    unit = db.require("simulation_intent", unit_id=ref["unit_id"])
    require(all(unit[key] == ref.get(key) for key in ("research_id", "batch_id", "group_sha")))
    require(db.exists("research_run", project_id=db.project_id, research_id=unit["research_id"]))
    if ref.get("intent_id") is not None:
        require(all(unit[key] == ref.get(key) for key in ("intent_id", "request_sha")))
    return unit


def original_attempt(db: Facts, unit, ref):
    attempt = latest_attempt(db, unit)
    require(attempt and all(attempt[key] == ref.get(key) for key in ("attempt_id", "attempt_no", "intent_id")))
    return attempt


def members(db: Facts, uid):
    return sorted(db.rows("research_expression", unit_id=uid), key=lambda row: row["member_no"])


def submission_manifest(db: Facts, uid):
    return member_digest(members(db, uid))


def member_digest(ordered_members):
    keys = (m["key_sha"] + (m["history_fingerprint"] or "") for m in ordered_members)
    return digest("".join(keys).encode())


def post_binding(db: Facts, pid):
    request = db.require("research_evidence", evidence_id=pid, kind="platform_request", owner_kind="intent")
    receipt = db.require("research_evidence", project_id=request["project_id"], owner_kind="intent",
                         owner_id=request["owner_id"], kind="platform_receipt", usage_key="platform_receipt",
                         parent_id=pid, source_sha=request["bytes_sha"], canonical_sha=request["canonical_sha"])
    return {"request_sha256": request["bytes_sha"], "receipt_sha256": receipt["bytes_sha"]}


def marker_identity(db: Facts, attempt):
    account = db.require("platform_account", columns=("account_namespace",))
    return {
        **post_binding(db, attempt["platform_request_id"]),
        "submission_attempt_id": attempt["attempt_id"].replace("-", ""),
        "task_id": attempt["task_id"], "account_namespace": account["account_namespace"],
        "submission_keys": sorted(m["key_sha"] for m in members(db, attempt["unit_id"])),
    }


def valid_send_marker(db: Facts, attempt, proof):
    if not proof or proof["contract"] != "post_marker_v1":
        return False
    doc = db.doc(proof["evidence_id"])
    if not isinstance(doc, dict):
        return False
    identity = {key: value for key, value in doc.items() if key not in ("admission_ready_at", "post_started_at")}
    if identity != marker_identity(db, attempt):
        return False
    try:
        ready = datetime.fromisoformat(doc["admission_ready_at"])
        sent = datetime.fromisoformat(doc["post_started_at"])
        return attempt["started_at"] <= ready <= sent <= proof["observed_at"]
    except (KeyError, TypeError, ValueError):
        return False


def budget_exceeded(db: Facts, unit):
    task_id = db.require("research_run", research_id=unit["research_id"], columns=("task_id",))["task_id"]
    quota = db.require("research_task", task_id=task_id, columns=("expression_limit",))["expression_limit"]
    return quota is not None and charged_expressions(db, task_id) + unit["member_count"] > quota


def case_results(db: Facts, scopes):
    """Every original Regular readback, including repeated identities in the same case."""
    results = {key: [] for key in scopes}
    if not results:
        return results
    batches = {r["batch_id"]: (r["research_id"], r["case_id"]) for r in db.rows(
        "research_batch", case_id=[cid for rid, cid in results], columns=("batch_id", "research_id", "case_id"),
    ) if (r["research_id"], r["case_id"]) in results}
    units = {r["unit_id"]: r for r in db.rows(
        "simulation_intent", batch_id=list(batches), kind="regular", status="READ_BACK",
        columns=("unit_id", "readback_id", "batch_id"),
    )}
    for row in db.rows("alpha_result", project_id=db.project_id, unit_id=list(units),
                       columns=("unit_id", "result_id", "readback_id", "alpha_id")):
        unit = units[row["unit_id"]]
        if row["readback_id"] == unit["readback_id"]:
            results[batches[unit["batch_id"]]].append(row)
    return results
