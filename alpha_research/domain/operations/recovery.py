"""Observe original attempts and authorize explicit abandonment without opening a new submission."""

import re

from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION

from .access import check_operation, checked_task
from .batch_facts import require_settle_ready
from .task_facts import visible_runs
from .common import Facts, Records, digest, encoded, reject, require
from .obligations import task_has_unsettled, task_has_unsettled_external
from .probes import close_probe
from .profile_state import probe_claim_open
from .recovery_scope import disposed_positions, recovery_authorizations, recovery_groups
from .simulation_attempts import UNSUBMITTED, cancel_unsubmitted, verified_unsent
from .simulation_facts import (
    latest_attempt, original_attempt, owned_unit, packet_from_attempt, unit_group,
)
from .simulations import accept_group_receipt, block_unit, commit_group_results, retain_group_diagnostic, settle_group
from .tasks import task_snapshot


_OPEN = ("running", "pending")


def _blocked(db, snapshot):
    if snapshot["contract_version"] != RESEARCH_CONTRACT_VERSION:
        return "CONTRACT_MISMATCH"
    if not snapshot["closed_at"] or db.launches.exists(task_id=snapshot["task_id"], closed_at=None):
        return "OWNER_EXIT_REQUIRED"
    if not db.accounts.exists(reconciled=True):
        return "ACCOUNT_NOT_RECONCILED"
    return None


def _eligible(db, runs, run, group, disposition):
    if not group.frozen or group.conflicts or run["contract_version"] != RESEARCH_CONTRACT_VERSION:
        return False
    if disposition:
        for post in group.attempts:
            if post["status"] != "PROVEN_UNSENT" or not verified_unsent(
                db, post, group.unit["request_sha"], post["settlement_id"], post["settled_at"],
            ):
                return False
    parent = run["parent_research_id"]
    if not parent:
        return True
    return bool(parent in runs and not runs[parent]["parent_research_id"] and run["workflow"] == "optimization"
                and group.branch.get("precheck_id")
                and db.subtasks.exists(research_id=parent, subtask_id=run["parent_subtask_id"])
                and db.results.exists(research_id=parent, result_id=run["source_result_id"],
                              alpha_id=run["source_alpha_id"]))


def _group_reason(group, eligible, tags, reviews):
    if group.conflicts:
        return "TRANSPORT_CONFLICT"
    if not eligible:
        return "UNVERIFIED_TARGET"
    if group.last.get("status") in ("SUBMITTING", "UNKNOWN"):
        if not group.last["marker_id"]:
            return "ORIGINAL_SENDER_PROOF_REQUIRED"
        if not group.last["location_path"]:
            return "PLATFORM_ACK_REQUIRED"
    if tags:
        return "TAG_VERIFICATION_REQUIRED"
    if reviews:
        return "INITIAL_REVIEW_REQUIRED"
    return None


def _actions(group, batch, disposition):
    diagnostic = group.unit["kind"] == "diagnostic"
    attempt = group.last.get("status")
    status = group.unit["status"]
    if batch["status"] in _OPEN:
        if disposition:
            return ["settle_probe" if diagnostic else "abandon_group"]
        if diagnostic and group.observations and (attempt == "TERMINAL_FAILURE" or status in (
            "CANCELLED_UNSENT", "BLOCKED", "BUDGET_SKIPPED", "BUDGET_EXHAUSTED",
        )):
            return ["settle_probe"]
    if status == "RESPONSE_RECEIVED" or (attempt in ("SUBMITTED", "UNKNOWN", "SUBMITTING") and group.last["marker_id"]):
        return ["reconcile"]
    return []


def _group_target(db, runs, run, batch, group, blocked):
    unit, last = group.unit, group.last
    status = unit["status"]
    disposition = (status in ("PUBLISHED", *UNSUBMITTED)
                   or (status == "OUTCOME_UNKNOWN" and last.get("status") == "PROVEN_UNSENT"))
    pending = status in ("POSTING", "OUTCOME_UNKNOWN", "RESPONSE_RECEIVED") and last.get("status") != "TERMINAL_FAILURE"
    results = [m for m in group.members if m["result_id"]]
    tags = sum(not m["tag_receipt_id"] for m in results) if unit["effective_type"] == "REGULAR" else 0
    reviews = sum(not m["review_id"] for m in results) if unit["kind"] != "diagnostic" else 0
    if not (disposition or pending or group.conflicts or tags or reviews or group.observations):
        return None
    eligible = _eligible(db, runs, run, group, disposition)
    return {
        **packet_from_attempt(unit, group.last), "unit_revision": unit["revision"], "batch_revision": batch["revision"],
        **{k: run[k] for k in ("parent_research_id", "parent_subtask_id", "source_result_id")},
        "branch_id": unit["branch_id"], "member_digest": group.member_digest,
        "members": [{k: m[k] for k in ("member_no", "key_sha", "observation_id")} for m in group.members],
        "published_launch_id": group.published_launch_id, "attempt_launch_id": last.get("launch_id"),
        "observation_id": group.observations[0] if group.observations else None, "observation_ids": group.observations,
        "transport_conflict_ids": [c["conflict_id"] for c in group.conflicts], "transport_conflicts": group.conflicts,
        "pending_disposition": disposition, "pending_readback": status == "RESPONSE_RECEIVED",
        "pending_tags": tags, "pending_reviews": reviews,
        "blocked_reason": blocked or _group_reason(group, eligible, tags, reviews),
        "allowed_actions": _actions(group, batch, disposition) if eligible and not blocked else [],
    }


def _before_group(probe, batch, blocked):
    return {
        "research_id": batch["research_id"], "batch_id": batch["batch_id"], "batch_revision": batch["revision"],
        "kind": "diagnostic", "observation_id": probe["observation_id"], "observation_ids": [probe["observation_id"]],
        "unit_id": None, "unit_revision": None, "status": "BEFORE_GROUP", "blocked_reason": blocked,
        "allowed_actions": ["settle_probe"] if not blocked and batch["status"] in _OPEN else [],
    }


def recovery_targets(db: Facts, expected):
    tid = expected["task_id"]
    snapshot = task_snapshot(db, tid)
    require(snapshot and all(snapshot[k] == expected.get(k) for k in ("launch_id", "revision")), "OPERATION_CONFLICT")
    blocked = _blocked(db, snapshot)
    runs = {r["research_id"]: r for r in visible_runs(db, project_id=db.project_id, task_id=tid)}
    targets = []
    batches = {b["batch_id"]: b for b in db.batches.find(research_id=list(runs))}
    groups = recovery_groups(db, list(batches))
    for bid, batch in batches.items():
        for group in groups[bid]:
            item = _group_target(db, runs, runs[batch["research_id"]], batch, group, blocked)
            if item:
                targets.append(item)
    probes = db.observations.find(batch_id=list(batches), status="IN_FLIGHT", unit_id=None)
    targets.extend(_before_group(p, batches[p["batch_id"]], blocked) for p in probes)
    targets.sort(key=lambda t: (t["research_id"], t["batch_id"], t["unit_id"] is None,
                                t["unit_id"] or "", t["observation_id"] or ""))
    decisions = []
    for row in disposed_positions(db, tid):
        batch = batches.get(row["batch_id"]) or db.batches.require(batch_id=row["batch_id"])
        decisions.append(dict(row, batch_status=batch["status"], batch_revision=batch["revision"],
                              settlement_id=(batch["outcome"] or {}).get("settlement_id")))
    return {
        "task_id": tid, "action_launch_id": snapshot["launch_id"], "action_revision": snapshot["revision"],
        "targets": targets, "pending_groups": snapshot["pending_groups"], "blocked_reason": blocked,
        "blocked_reasons": sorted({item["blocked_reason"] for item in targets if item["blocked_reason"]}),
        "pending_dispositions": sum(t.get("pending_disposition", False) for t in targets),
        "pending_readbacks": sum(t.get("pending_readback", False) for t in targets),
        "pending_tags": sum(t.get("pending_tags", 0) for t in targets),
        "pending_reviews": sum(t.get("pending_reviews", 0) for t in targets),
        "pending_probes": sum(len(t["observation_ids"]) for t in targets),
        "recovery_actions": [] if blocked else recovery_authorizations(db, tid, groups), "dispositions": decisions,
    }


def observe_original(db: Records, ref, step, raw):
    unit = owned_unit(db, ref)
    attempt = original_attempt(db, unit, ref)
    scope = ref["observation_scope"]
    checked_task(db, scope)
    require(any(t["unit_id"] == unit["unit_id"] and t["attempt_id"] == attempt["attempt_id"]
                and "reconcile" in t["allowed_actions"] for t in recovery_targets(db, scope)["targets"]), "OPERATION_CONFLICT")
    if step == "attach" and raw is None:
        return accept_group_receipt(db, ref, False)
    if step == "diagnostic":
        return retain_group_diagnostic(db, ref, raw)
    if step == "terminal":
        return settle_group(db, ref, raw)
    if step == "readback":
        return commit_group_results(db, ref, raw)
    reject("DATABASE_ACCESS_DENIED")


def settlement_blockers(db: Facts, batch, work):
    bid = batch["batch_id"]
    blockers = [work["blocked_reason"]] if work["blocked_reason"] else []
    if batch["status"] not in _OPEN or batch["generation_id"] is not None:
        blockers.append("BATCH_STATE_CHANGED")
    if db.model_calls.exists(batch_id=bid, status=("IN_FLIGHT", "UNKNOWN")):
        blockers.append("UNSETTLED_MODEL")
    if probe_claim_open(db, bid):
        blockers.append("OPEN_PROBE")
    groups = recovery_groups(db, [bid])[bid]
    if (any(item["batch_id"] == bid for item in work["targets"])
            or any(g.conflicts or any(not t["settled_at"] for t in g.attempts) for g in groups)):
        blockers.append("ORIGINAL_GROUP_WORK_REQUIRED")
    if any(g.unit["status"] == "READ_BACK" and g.branch and not g.branch["aftercheck_id"] for g in groups):
        blockers.append("SOURCE_CHECK_REQUIRED")
    return blockers


def _current_batch(batch):
    return dict(batch_id=batch.get("batch_id"), batch_revision=batch.get("revision"), batch_status=batch.get("status"),
                reason=batch.get("reason_code"), settlement_id=(batch.get("outcome") or {}).get("settlement_id"))


def disposition_receipt(db: Facts, tid, op):
    evidence = db.evidence.get(project_id=db.project_id, owner_kind="disposition", owner_id=tid,
                      kind="group_disposition", usage_key=op)
    if not evidence:
        return None
    doc = db.doc(evidence["evidence_id"])
    request = doc["input"]
    if request["task_id"] != tid:
        return None
    if not db.tasks.exists(task_id=tid, project_id=db.project_id, deleted_at=None):
        return dict(operation_id=op, status="DELETED")
    batch = db.batches.get(research_id=request["research_id"], batch_id=request["batch_id"])
    reason = None
    if not batch:
        reason = "EVIDENCE_UNAVAILABLE"
    elif not batch["settled_at"]:
        blockers = settlement_blockers(db, batch, recovery_targets(db, task_snapshot(db, tid)))
        reason = blockers[0] if blockers else "SETTLEMENT_REQUIRED"
    return dict(doc["decision"], replayed=True, new_disposition=False, current_batch=_current_batch(batch or {}),
                pending_settlement=reason)


def _disposition_target(db, request):
    required = {"task_id", "operation_id", "launch_id", "revision", "research_id", "batch_id", "batch_revision"}
    allowed = required | {"action", "contract_version", "unit_id", "unit_revision", "group_sha",
                          "member_digest", "reason", "confirm_abandon", "observation_id"}
    op, action = request.get("operation_id"), request.get("action")
    require(all(request.get(k) is not None for k in required) and {"unit_id", "unit_revision"} <= request.keys()
            and isinstance(op, str) and re.fullmatch("[0-9a-f]{32}", op)
            and (action != "settle_probe" or request.get("observation_id"))
            and (action != "abandon_group" or request["unit_id"])
            and (request["unit_id"] is None or (request.get("group_sha") and request["unit_revision"] is not None)),
            "PRECONDITION_REQUIRED")
    check_operation(db, op)
    require(request.keys() <= allowed and action in ("settle_probe", "abandon_group")
            and (action != "abandon_group" or request.get("observation_id") is None))
    checked_task(db, dict(request, contract_version=RESEARCH_CONTRACT_VERSION))
    for target in recovery_targets(db, request)["targets"]:
        if (all(target[k] == request[k] for k in ("research_id", "batch_id", "unit_id"))
                and action in target["allowed_actions"]
                and (action != "settle_probe" or request["observation_id"] in target["observation_ids"])):
            require(all(target.get(k) == request.get(k) for k in ("batch_revision", "unit_revision", "group_sha")), "OPERATION_CONFLICT")
            return target
    reject("OPERATION_CONFLICT")


def _abandon(db, request, target, unit, reason):
    require(request.get("confirm_abandon") is True and reason and request.get("member_digest"), "PRECONDITION_REQUIRED")
    require(target["member_digest"] == request["member_digest"], "OPERATION_CONFLICT")
    if unit["status"] == "PUBLISHED":
        require(not unit["intent_id"] and not unit["charged_at"] and not latest_attempt(db, unit))
        return block_unit(db, unit, reason)
    return cancel_unsubmitted(db, unit, dict(operation_id=request["operation_id"], reason=reason))


def _close_claims(db, request, unit, reason, abandon):
    key = dict(batch_id=request["batch_id"], unit_id=unit.get("unit_id"), status="IN_FLIGHT")
    if not abandon:
        key["observation_id"] = request["observation_id"]
    probes = db.observations.find(**key)
    require(len(probes) == (unit["member_count"] if abandon else 1))
    claims = []
    group = unit_group(db, unit) if unit else None
    for claim in sorted(probes, key=lambda c: c["member_no"]):
        oid = claim["observation_id"]
        if group:
            require(group["members"][claim["member_no"] - 1]["variant"]["observation_id"] == oid)
        closed = close_probe(db, oid, reason or "original diagnostic not executed")
        claims.append(dict(observation_id=oid, status=closed["status"], proof_id=closed["proof_id"]))
    return claims


def dispose_group(db: Records, request):
    require(isinstance(request, dict), "PRECONDITION_REQUIRED")
    op = request.get("operation_id")
    prior = db.evidence.get(project_id=db.project_id, kind="group_disposition", usage_key=op)
    if prior:
        original = db.doc(prior["evidence_id"])
        if not db.tasks.exists(project_id=db.project_id, deleted_at=None,
                         task_id=original["input"]["task_id"]):
            return dict(operation_id=op, status="DELETED", replayed=True, new_disposition=False)
        require(encoded(original["input"]) == encoded(request), "OPERATION_CONFLICT")
        batch = db.batches.get(research_id=request["research_id"], batch_id=request["batch_id"])
        return dict(original["decision"], replayed=True, new_disposition=False,
                    current_batch=_current_batch(batch) if batch else None)
    target = _disposition_target(db, request)
    reason = (request.get("reason") or "").strip()
    abandon = target.get("pending_disposition", False)
    unit = owned_unit(db, request) if request["unit_id"] else {}
    if abandon:
        unit = _abandon(db, request, target, unit, reason)
    claims = _close_claims(db, request, unit, reason, abandon) if request["action"] == "settle_probe" else []
    batch = db.batches.require(batch_id=request["batch_id"])
    decision = dict(operation_id=op, action=request["action"], task_id=request["task_id"], unit_id=unit.get("unit_id"),
                    status=unit.get("status", "BEFORE_GROUP"), charged_at=unit.get("charged_at"), claims=claims,
                    batch_id=batch["batch_id"], unit_revision=unit.get("revision"), batch_status=batch["status"],
                    remaining=recovery_targets(db, request))
    db.proof("disposition", request["task_id"], op, "group_disposition", dict(input=request, decision=decision),
             unit.get("close_id") or unit.get("inputs_id"), digest(encoded(request)))
    return dict(decision, new_disposition=True, replayed=False)


def _settle_batch(db, run, batch, owner, launch_id, positions, retained):
    """A failed batch is only attributed to a user stop with evidence from this generation."""
    require_settle_ready(db, batch["batch_id"])
    stopped = False
    if owner["stop_requested_at"]:
        launch = db.launches.require(launch_id=launch_id, task_id=owner["task_id"])
        stopped = launch["session_stop_at"] is not None or launch["status"] == owner["status"] == "cancelled"
    status = "stopped" if stopped else "failed"
    reason = "USER_STOP" if stopped else ("DIAGNOSTIC_INCOMPLETE" if run["mode"] == "field_prestudy" else "GROUP_ABANDONED")
    receipt = dict(research_id=run["research_id"], batch_id=batch["batch_id"], revision=batch["revision"],
                   status=status, reason_code=reason, generation_cursor=batch["generation_cursor"])
    proof = db.proof("batch", batch["batch_id"], f"settle:{batch['revision']}", "batch_settlement",
                     receipt, run["request_id"], owner["request_sha"],
                     metadata=dict(launch_id=launch_id, dispositions=positions))
    outcome = dict(batch["outcome"] or {}, settlement_id=proof, dispositions=positions,
                   retained_results=retained, coverage_complete=False)
    now = db.now()
    return db.batches.update(batch, status=status, reason_code=reason, settled_at=now, outcome=outcome,
                     revision=batch["revision"] + 1, updated_at=now), proof


def _batch_decision(db, run, batch, owner, launch_id, positions, work):
    bid, revision = batch["batch_id"], batch["revision"]
    proof, blockers = None, []
    units = {u["unit_id"]: u["readback_id"] for u in db.intents.find(batch_id=bid)}
    results = db.results.find(research_id=run["research_id"], unit_id=list(units)) if units else []
    retained = [r["result_id"] for r in sorted(results, key=lambda x: (x["unit_id"], x["member_no"]))
                if r["readback_id"] == units[r["unit_id"]]]
    if batch["settled_at"]:
        original = db.evidence.get(project_id=db.project_id, owner_kind="batch", owner_id=bid,
                          kind="batch_settlement", usage_key=f"settle:{revision - 1}", parent_id=run["request_id"])
        if original:
            proof = original["evidence_id"]
            revision -= 1
    else:
        blockers = settlement_blockers(db, batch, work)
        if not blockers:
            batch, proof = _settle_batch(db, run, batch, owner, launch_id, positions, retained)
    return dict(research_id=run["research_id"], batch_id=bid, batch_revision=batch["revision"],
                original_revision=revision, batch_status=batch["status"], reason=batch["reason_code"],
                settlement_id=proof, dispositions=positions, retained_results=retained, blocked_reasons=blockers)


def settle_disposed_batches(db: Records, expected):
    owner = checked_task(db, expected)
    tid = owner["task_id"]
    require(owner["contract_version"] == RESEARCH_CONTRACT_VERSION and db.accounts.exists(reconciled=True)
            and not db.launches.exists(task_id=tid, closed_at=None), "OPERATION_CONFLICT")
    abandoned = disposed_positions(db, tid)
    if not abandoned:
        return dict(task_id=tid, batches=[])
    work = recovery_targets(db, expected)
    affected = {(d["research_id"], d["batch_id"]) for d in abandoned
                if "operation_id" not in expected or d["operation_id"] == expected["operation_id"]}
    decisions = []
    for rid, bid in sorted(affected):
        run = db.runs.get(project_id=db.project_id, task_id=tid, deleted_at=None, research_id=rid)
        if not run:
            continue
        batch = db.batches.require(research_id=rid, batch_id=bid)
        positions = [{k: d[k] for k in ("unit_id", "operation_id", "proof_id")} for d in abandoned if d["batch_id"] == bid]
        decisions.append(_batch_decision(db, run, batch, owner, expected["launch_id"], positions, work))
    return dict(task_id=tid, batches=decisions, external_unsettled=task_has_unsettled_external(db, tid),
                unsettled=task_has_unsettled(db, tid), pending_groups=task_snapshot(db, tid)["pending_groups"])
