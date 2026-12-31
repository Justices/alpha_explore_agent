"""Reconcile reservations and distinct, independently verified external requests."""

from datetime import datetime, timezone
import re

from alpha_research.domain.simulation_limits import MAX_SLOTS
from .common import require

CHECK = "brain_occupancy_check"
V2 = CHECK + "_v2"


def occupancy_instant(stamp):
    if isinstance(stamp, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|\+00:00)", stamp):
        try:
            return datetime.fromisoformat(stamp)
        except ValueError:
            pass
    return None


def _checks(db, **keys):
    return db.rows("research_evidence", owner_kind="platform_account", owner_id=db.account_id,
                   kind=CHECK, **keys)


def _valid(db, item, doc):
    meta = item["provenance"]
    if not (isinstance(doc, dict) and meta.get("issuer") == "task_service_v1"
            and doc.get("account_id") == meta.get("account_id") == db.account_id
            and doc.get("contract") == meta.get("contract") == V2
            and all(doc.get(k) == meta.get(k) for k in ("summary", "coverage", "active_until"))
            and isinstance(doc.get("summary"), dict) and doc["summary"].get("checked_at") == item["usage_key"]):
        return False
    coverage, deadlines = doc.get("coverage"), doc.get("active_until")
    if not (isinstance(coverage, dict) and coverage.get("disjoint") is True and coverage.get("complete") is True
            and isinstance(coverage.get("manifest_id"), str) and coverage["manifest_id"].strip()
            and isinstance(coverage.get("requests"), list) and isinstance(deadlines, list)
            and len(coverage["requests"]) == len(deadlines)):
        return False
    ids = set()
    for req, until in zip(coverage["requests"], deadlines):
        rid = req.get("request_id") if isinstance(req, dict) else None
        if (not isinstance(rid, str) or not rid or rid != rid.strip() or rid in ids
                or req.get("active_until") != until or not occupancy_instant(until)):
            return False
        ids.add(rid)
    if ids:
        identifiers = ("attempt_id", "platform_request_id", "location_path")
        if any(str(v) in ids for r in db.rows("submission_attempt", columns=identifiers)
               for v in r.values() if v is not None):
            return False
        for row in db.rows("research_evidence", owner_kind="submission_attempt", kind="transport_ack"):
            if db.doc(row["evidence_id"]).get("location") in ids:
                return False
    return True


def external_capacity(db, at_time):
    checks = _checks(db, contract=V2)
    result = dict(slots=None, observed=None, next_expiry=None)
    if not checks:
        return dict(result, slots=0, basis="NO_V2")
    groups = {}
    for item in checks:
        groups.setdefault(occupancy_instant(item["usage_key"]), []).append(item)
    # A malformed observation cannot safely be ranked below any known instant.
    latest = None if None in groups else max(groups)
    items = groups[latest]
    result["observed"] = items[0]["usage_key"]
    if len({item["bytes_sha"] for item in items}) > 1:
        return dict(result, basis="CONFLICT")
    try:
        doc = db.doc(items[0]["evidence_id"])
        if latest is None or not all(_valid(db, row, doc) for row in items):
            return dict(result, basis="INVALID")
    except (ValueError, UnicodeError):
        return dict(result, basis="INVALID")
    if latest > at_time:
        return dict(result, basis="FUTURE")
    active = [d for value in doc["active_until"] if (d := occupancy_instant(value)) > at_time]
    return dict(result, basis="VERIFIED", slots=len(active), next_expiry=min(active, default=None))


def capacity(db):
    peer = external_capacity(db, db.now())
    launches = [l for l in db.rows("task_execution", closed_at=None) if l["reserved_slots"] is not None]
    pending = {r["task_id"]: r["pending_groups"] for r in db.rows("pending_capacity")}
    used = pending.copy()
    for launch in launches:
        tid = launch["task_id"]
        used[tid] = max(launch["reserved_slots"], used.get(tid, 0))
    managed = sum(used.values())
    total = None if peer["slots"] is None else managed + peer["slots"]
    return dict(occupied=total, zero_slot_tasks=sum(l["reserved_slots"] == 0 for l in launches),
                managed_occupied=managed, external_occupied=peer["slots"], capacity_basis=peer["basis"],
                basis_checked_at=peer["observed"], next_expiry=peer["next_expiry"],
                capacity_valid=total is not None and total <= MAX_SLOTS), launches, pending


def capacity_valid(db):
    return capacity(db)[0]["capacity_valid"]


def ensure_capacity(db):
    require(capacity_valid(db), "P0410")


def reserve_capacity(db, task):
    status, _, pending = capacity(db)
    own, slots = pending.get(task["task_id"], 0), task["slots"]
    require(status["capacity_valid"] and (slots or (status["zero_slot_tasks"] < 2 and own == 0))
            and status["occupied"] + max(0, slots - own) <= MAX_SLOTS, "P0410")


def runtime_status(db):
    status, launches, _ = capacity(db)
    account = db.require("platform_account", columns=("reconciled", "stop_requested", "queue_revision", "runtime_epoch"))
    tasks = {t["task_id"]: t for t in db.rows("task_summary", project_id=db.project_id)}
    status.update(account, queue_paused=account["stop_requested"],
                  queued=sum(t["status"] == "queued" for t in tasks.values()),
                  unconfirmed=[dict(task_id=l["task_id"], launch_id=l["launch_id"], stage=l["status"],
                                    reserved_slots=l["reserved_slots"])
                               for l in sorted(launches, key=lambda r: (r["created_at"], r["task_id"]))
                               if l["task_id"] in tasks])
    checks = _checks(db, project_id=db.project_id, contract=(CHECK + "_v1", V2))
    if checks:
        minimum = datetime.min.replace(tzinfo=timezone.utc)
        latest = max(checks, key=lambda r: (occupancy_instant(r["usage_key"]) or minimum, r["saved_at"]))
        summary = latest["provenance"].get("summary") or {}
        status["last_capacity_check"] = {k: summary.get(k) for k in (
            "checked_at", "processing", "unreadable", "missing_location")}
    return status
