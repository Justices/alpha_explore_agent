"""Publish, admit and close a durable group in one transaction per external boundary."""

import json
import re
from uuid import uuid4

from alpha_research.simulation.members import member_payload, readback_metrics, verify_definition

from .access import authorized_run, recovery_step_permitted
from .batch_facts import attribution_parts
from .capacity import capacity_valid, ensure_capacity
from .catalog import freeze_catalog_input
from .task_facts import visible_run
from .common import Facts, Records, digest, encoded, instant, reject, require
from .history import register_history
from .recovery_scope import disposed_positions
from .simulation_attempts import (
    LOCATION, UNSUBMITTED, attempt_proofs, cancel_duplicate, cancel_unsubmitted, ensure_consistent,
    history_rejection_id, members_available, record_unsent_evidence, revise_unit, set_submission_keys, settle_attempt,
    validate_diagnostic, validate_terminal, verified_unsent,
)
from .simulation_facts import (
    budget_exceeded, case_results, latest_attempt, marker_identity, members, original_attempt, owned_unit, post_binding,
    submission_manifest, unit_group, unit_packet, valid_send_marker,
)
from .simulation_inputs import in_sealed_plan, record_expressions, validate_inputs, verify_embedded_settings


def _batch(db, run, bid):
    return db.batches.require(research_id=run["research_id"], batch_id=bid,
                      status="running", settled_at=None)


def dispatch_context(db: Records, worker, bid, did):
    run = authorized_run(db, worker, "postprocess", bid)
    batch = _batch(db, run, bid)
    events = db.events.find(batch_id=bid, columns=("seq", "dispatch_id", "launch_id", "execution_id"))
    latest = max((e for e in events if e["dispatch_id"]), key=lambda e: e["seq"], default=None)
    require(latest and latest["dispatch_id"] == did and latest["launch_id"] == worker["launch_id"]
            and latest["execution_id"] == worker["execution_id"])
    account = db.accounts.require(columns=("settings_at", "operators_at"))
    frozen = {}
    for kind in ("settings", "operators"):
        evidence = db.evidence.get(project_id=db.project_id, owner_kind="batch", owner_id=bid,
                          kind=kind, usage_key=kind)
        if evidence:
            frozen[kind] = evidence["evidence_id"]
        else:
            authorized_run(db, worker, "publish", bid)
            frozen[kind] = freeze_catalog_input(db, kind, db.account_id, account[kind + "_at"], "batch",
                                                bid, kind, "execution:" + db.project_id)
    fields = dataset = None
    pool = batch["context_id"] if batch["native_run_id"] and batch["context_id"] else batch["pool_id"]
    if pool:
        dataset = db.evidence.require(evidence_id=pool, project_id=db.project_id, kind="fields")["dataset_id"]
        fields = db.doc(pool)
        if isinstance(fields, dict):
            fields = fields["fields"]
    return {
        "fields": fields, "dataset_id": dataset, "ppa": run["ppa"], "workflow": run["workflow"], "mode": run["mode"],
        "origin_alpha_id": run["source_alpha_id"], "family": run["source_type"], "region": run["request_region"],
        "operators": db.doc(frozen["operators"])["operators"], "settings": db.doc(frozen["settings"]),
        "operators_id": frozen["operators"], "settings_id": frozen["settings"], "pool_id": pool,
    }


def publish_unit(db: Records, worker, raw):
    group = json.loads(raw)
    bid, did, key, sha = group["batch_id"], group["dispatch_id"], group["group_key"], digest(raw)
    run = authorized_run(db, worker, "publish", bid)
    rid = run["research_id"]
    existing = db.intents.get(research_id=rid, group_key=key)
    if existing:
        require(existing["group_sha"] == sha)
        return dict(unit_packet(db, existing), new_publication=False)
    batch = _batch(db, run, bid)
    event = db.events.require(research_id=rid, batch_id=bid, stream_kind="execution", dispatch_id=did,
                       execution_id=worker["execution_id"], launch_id=worker["launch_id"])
    settings = validate_inputs(db, run, batch, group)
    uid, now = str(uuid4()), db.now()
    proof = db.proof("unit", uid, "group", "simulation_inputs", raw, event["proof_id"], sha)
    unit = db.intents.add(unit_id=uid, research_id=rid, batch_id=bid, dispatch_id=did,
                     kind=group["kind"], group_key=key, member_count=len(group["members"]), group_sha=sha,
                     inputs_id=batch["pool_id"] if run["parent_research_id"] else proof, status="PUBLISHED",
                     published_at=now, revision=1, updated_at=now, **settings)
    verify_embedded_settings(db, run, batch, unit)
    record_expressions(db, run, batch, unit, group["members"], proof)
    return dict(unit_packet(db, unit), new_publication=True)


def _prepare(db, worker, run, unit, did):
    if unit["intent_id"]:
        return unit
    require(unit["status"] == "PUBLISHED")
    authorized_run(db, worker, "publish", unit["batch_id"])
    _batch(db, run, unit["batch_id"])
    iid = str(uuid4())
    raw = encoded(dict(intent_id=iid, group_sha=unit["group_sha"], request=unit_group(db, unit)))
    sha = digest(raw)
    proof = db.proof("intent", iid, "request", "simulation_request", raw, unit["inputs_id"], unit["group_sha"], sha)
    return revise_unit(db, unit, status="PREPARED", intent_id=iid, request_id=proof, request_sha=sha, dispatch_id=did)


def _charge(db, run, unit, did):
    require(unit["intent_id"] and unit["status"] != "CANCELLED_UNSENT")
    if unit["charged_at"]:
        return unit
    if budget_exceeded(db, unit):
        if unit["status"] == "BUDGET_EXHAUSTED":
            return unit
        require(unit["status"] in UNSUBMITTED and not latest_attempt(db, unit))
        return revise_unit(db, unit, status="BUDGET_EXHAUSTED", reason="BUDGET_EXHAUSTED")
    require(unit["status"] in UNSUBMITTED)
    batch = _batch(db, run, unit["batch_id"])
    require(not batch["native_run_id"] or batch["platform_batch_id"])
    require(members_available(db, run, unit, held=False, reject_duplicate=True))
    return revise_unit(db, unit, dispatch_id=did, charged_at=db.now())


def block_unit(db, unit, reason):
    require(unit["status"] == "PUBLISHED" and reason and reason.strip())
    proof = db.proof("unit", unit["unit_id"], "block", "queue_blocked",
                     dict(dispatch_id=unit["dispatch_id"], batch_id=unit["batch_id"], reason=reason),
                     unit["inputs_id"], unit["group_sha"])
    return revise_unit(db, unit, status="BLOCKED", reason=reason, close_id=proof)


def prepare_group(db: Records, worker, ref, did, action, reason):
    run = authorized_run(db, worker, "charge", ref["batch_id"])
    unit = owned_unit(db, ref)
    require(unit["research_id"] == run["research_id"]
            and db.events.exists(batch_id=unit["batch_id"], research_id=unit["research_id"],
                          stream_kind="execution", dispatch_id=did, launch_id=worker["launch_id"]))
    if action == "prepare":
        unit = _prepare(db, worker, run, unit, did)
    elif action == "charge":
        unit = _charge(db, run, unit, did)
    elif action == "history_duplicate":
        batch = _batch(db, run, unit["batch_id"])
        group = unit_group(db, unit)
        require(group["group_key"] == unit["group_key"] and ref["intent_id"] == unit["intent_id"]
                and in_sealed_plan(db, batch, group))
        unit = cancel_duplicate(db, run, unit, worker["launch_id"], did)
        return dict(unit_packet(db, unit), history_rejection_id=unit["close_id"])
    elif action == "skip":
        _batch(db, run, unit["batch_id"])
        require(unit["status"] == "PUBLISHED" and budget_exceeded(db, unit))
        unit = revise_unit(db, unit, status="BUDGET_SKIPPED", reason="expression_limit", dispatch_id=did)
    elif action == "block":
        unit = block_unit(db, unit, reason)
    elif action == "cancel" and reason and reason.strip():
        if unit["status"] != "CANCELLED_UNSENT":
            unit = cancel_unsubmitted(db, unit, dict(launch_id=worker["launch_id"], reason=reason))
    else:
        reject()
    return unit_packet(db, unit)


def _submission_rights(db, worker, unit, *, held):
    rid, bid, iid = unit["research_id"], unit["batch_id"], unit["intent_id"]
    run = authorized_run(db, worker, "submit", bid, iid)
    require(rid == run["research_id"] and iid and unit["charged_at"])
    task = run["task_id"]
    require(db.tasks.exists(task_id=task, deleted_at=None, stop_requested_at=None))
    runtime = db.accounts.require(columns=("runtime_epoch",), runtime_id=worker["runtime_id"],
                         reconciled=True, stop_requested=False)
    launch = db.launches.require(task_id=task, launch_id=worker["launch_id"], closed_at=None,
                        runtime_epoch=runtime["runtime_epoch"], runtime_id=worker["runtime_id"], status="running",
                        execution_id=worker["execution_id"], session_status="running", session_stop_at=None)
    batch = db.batches.require(research_id=rid, batch_id=bid, settled_at=None)
    require(not batch["native_run_id"] or batch["platform_batch_id"])
    if launch["command_kind"] == "intent":
        require(launch["target_ref"] == iid and unit["status"] in ("POSTING", "OUTCOME_UNKNOWN"))
        require(batch["status"] in ("running", "pending"))
    else:
        require(batch["status"] == "running")
        require(any(row["dispatch_id"] for row in db.events.find(research_id=rid, batch_id=bid,
                                                          launch_id=worker["launch_id"], columns=("dispatch_id",))))
    if not held:
        own = len(db.attempts.find(task_id=task, settled_at=None, columns=("attempt_id",)))
        require(launch["reserved_slots"] > own)
    verify_embedded_settings(db, run, batch, unit)
    ensure_consistent(db, unit)
    if not members_available(db, run, unit, held=held, reject_duplicate=not held):
        # History can be synchronized between admission and the final send gate.
        # The original sender must be able to close the still-unmarked attempt.
        if held:
            return None
        reject()
    return launch


def _request(db, unit, payloads, manifest):
    iid = unit["intent_id"]
    body = payloads[0] if len(payloads) == 1 else payloads
    raw = encoded(dict(body=body, intent_id=iid))
    pid = db.proof("intent", iid, "platform_request", "platform_request", raw, unit["request_id"],
                   unit["request_sha"], manifest)
    db.proof("intent", iid, "platform_receipt", "platform_receipt",
             dict(group_sha=unit["group_sha"], manifest=manifest, inputs_id=unit["inputs_id"],
                  intent_id=iid, charged_at=unit["charged_at"]), pid, digest(raw), manifest)
    return pid


def _binding(db, worker, pid, manifest):
    return dict(post_binding(db, pid), manifest=manifest, launch_id=worker["launch_id"],
                execution_id=worker["execution_id"], runtime_id=worker["runtime_id"])


def admit_group(db: Records, worker, ref, previous):
    unit = owned_unit(db, ref)
    require(ref.get("intent_id") == unit["intent_id"])
    launch = _submission_rights(db, worker, unit, held=False)
    prior = latest_attempt(db, unit)
    require((prior or {}).get("attempt_id") == previous)
    payloads = [m["payload"] for m in unit_group(db, unit)["members"]]
    manifest = submission_manifest(db, unit["unit_id"])
    if prior:
        require(prior["status"] == "PROVEN_UNSENT" and unit["status"] in ("POSTING", "OUTCOME_UNKNOWN"))
        require(verified_unsent(db, prior, unit["request_sha"], prior["settlement_id"], prior["settled_at"]))
        pid = prior["platform_request_id"]
        require(db.evidence.exists(evidence_id=pid, project_id=db.project_id, owner_kind="intent",
                          owner_id=unit["intent_id"], kind="platform_request", parent_id=unit["request_id"],
                          source_sha=unit["request_sha"], canonical_sha=manifest))
    else:
        require(unit["status"] in UNSUBMITTED and launch["command_kind"] in ("start", "resume", "continue"))
        pid = _request(db, unit, payloads, manifest)
    aid = str(uuid4())
    authorization = db.proof(
        "submission_attempt", aid, worker["launch_id"], "recovery_authorization" if prior else "submission_admission",
        dict(attempt_id=aid, previous=previous, request=pid, execution_id=worker["execution_id"],
             intent_id=unit["intent_id"]), prior["settlement_id"] if prior else pid, unit["request_sha"], manifest,
    )
    db.attempts.add(attempt_id=aid, unit_id=unit["unit_id"], intent_id=unit["intent_id"],
              attempt_no=prior["attempt_no"] + 1 if prior else 1, task_id=launch["task_id"],
              launch_id=worker["launch_id"], platform_request_id=pid, admission_id=authorization,
              status="SUBMITTING", started_at=db.now())
    set_submission_keys(db, unit, True)
    if not prior:
        unit = revise_unit(db, unit, status="POSTING")
    ensure_capacity(db)
    return dict(unit_packet(db, unit), sealed_request=db.raw(pid).decode(), member_payloads=payloads,
                binding=_binding(db, worker, pid, manifest))


def _original_sender(db, worker, unit, attempt, *, active):
    require(worker["task_id"] == attempt["task_id"] and worker["launch_id"] == attempt["launch_id"]
            and worker["research_id"] == unit["research_id"])
    launch = db.launches.require(launch_id=attempt["launch_id"], task_id=attempt["task_id"],
                        lease_token=worker["lease"], execution_id=worker["execution_id"])
    if active:
        require(launch["closed_at"] is None and db.accounts.exists(runtime_id=launch["runtime_id"],
                                                         runtime_epoch=launch["runtime_epoch"]))
    return launch


def mark_group(db: Records, worker, ref):
    unit = owned_unit(db, ref)
    attempt = original_attempt(db, unit, ref)
    require(db.holds_runtime() and attempt["status"] == "SUBMITTING" and not attempt["marker_id"])
    launch = _original_sender(db, worker, unit, attempt, active=True)
    require(launch["runtime_id"] == worker["runtime_id"])
    manifest = submission_manifest(db, unit["unit_id"])
    binding = ref["binding"]
    require({k: v for k, v in binding.items() if k not in ("generation", "wire_sha256")}
            == _binding(db, worker, attempt["platform_request_id"], manifest))
    require(re.fullmatch("[0-9]+", str(binding["generation"])) and re.fullmatch("[0-9a-f]{64}", binding["wire_sha256"]))
    require(binding["wire_sha256"] == digest(encoded(db.doc(attempt["platform_request_id"])["body"])))
    require(not db.evidence.exists(owner_kind="submission_attempt", owner_id=attempt["attempt_id"],
                          kind=("transport_ack", "proven_unsent", "transport_conflict")))
    if (not capacity_valid(db) or not db.accounts.exists(reconciled=True, stop_requested=False)
            or not db.tasks.exists(task_id=attempt["task_id"], stop_requested_at=None, deleted_at=None)):
        return {"rejected": "SUBMISSION_BLOCKED"}
    if not _submission_rights(db, worker, unit, held=True):
        return {"rejected": "SUBMISSION_BLOCKED"}
    marker = dict(marker_identity(db, attempt), admission_ready_at=attempt["started_at"], post_started_at=db.now())
    mid = db.proof("submission_attempt", attempt["attempt_id"], "post:" + attempt["launch_id"], "post_started",
                   marker, attempt["platform_request_id"], unit["request_sha"], manifest,
                   "post_marker_v1", {"binding": binding})
    require(valid_send_marker(db, attempt, db.evidence.require(evidence_id=mid)))
    db.attempts.update(attempt, marker_id=mid)
    return dict(unit_packet(db, unit), binding=binding)


def transport_conflict(db: Records, unit, attempt, incoming):
    """Keep both observations and require reconciliation before proceeding."""
    aid, sha = attempt["attempt_id"], digest(encoded(incoming))
    key = "conflict:" + sha
    prior = db.evidence.get(project_id=db.project_id, owner_kind="submission_attempt",
                   owner_id=aid, usage_key=key)
    if prior:
        proof = prior["evidence_id"]
    else:
        existing = sorted(e["evidence_id"] for e in attempt_proofs(db, attempt)
                          if e["kind"] in ("transport_ack", "proven_unsent", "transport_observation"))
        proof = db.proof("submission_attempt", aid, key, "transport_conflict",
                         dict(incoming=incoming, unit_id=unit["unit_id"], task_id=attempt["task_id"],
                              attempt_id=aid, marker_id=attempt["marker_id"], original_state=attempt["status"],
                              existing=existing or None), attempt["marker_id"], unit["request_sha"], sha)
    account = db.accounts.require(columns=("account_id", "reconciled"))
    if account["reconciled"]:
        db.accounts.update(account, reconciled=False, changed_at=db.now())
    return {"conflict_id": proof}


def _send_marker(db, unit, attempt):
    marker = db.evidence.require(project_id=db.project_id, evidence_id=attempt["marker_id"],
                        parent_id=attempt["platform_request_id"], source_sha=unit["request_sha"],
                        owner_kind="submission_attempt", owner_id=attempt["attempt_id"], kind="post_started")
    require(valid_send_marker(db, attempt, marker))
    return marker


def unsent_group(db: Records, worker, ref, observation):
    unit = owned_unit(db, ref)
    attempt = original_attempt(db, unit, ref)
    _original_sender(db, worker, unit, attempt, active=observation is None)
    require((observation is None) == (attempt["marker_id"] is None))
    if observation is not None:
        source = _send_marker(db, unit, attempt)["provenance"]["binding"]
        require(source["launch_id"] == attempt["launch_id"] and source["execution_id"] == worker["execution_id"])
        origin = db.accounts.require(columns=("origin",))["origin"]
        require(observation == dict(operation="POST_SIMULATIONS", kind="ConnectTimeout", stage="connect",
                                    target=origin + "/simulations", attempt_id=attempt["attempt_id"],
                                    marker_id=attempt["marker_id"], binding=source, observed_at=observation["observed_at"]))
        instant(observation["observed_at"])
    if attempt["ack_at"] or any(
        e["kind"] in ("transport_ack", "transport_conflict") or e["usage_key"] == "ack"
        or (e["kind"] == "transport_observation" and db.doc(e["evidence_id"]) != observation)
        for e in attempt_proofs(db, attempt)
    ):
        return transport_conflict(db, unit, attempt, {"unsent": observation})
    if attempt["status"] == "PROVEN_UNSENT":
        require(verified_unsent(db, attempt, unit["request_sha"], attempt["settlement_id"], attempt["settled_at"]))
        return unit_packet(db, unit)
    require(attempt["settled_at"] is None)
    proof = record_unsent_evidence(db, unit, attempt, observation)
    return unit_packet(db, settle_attempt(db, unit, attempt, "PROVEN_UNSENT", proof))


def _ack_bound(db, unit, attempt, evidence):
    return (evidence["kind"] == "transport_ack" and evidence["usage_key"] == "ack"
            and evidence["project_id"] == db.project_id and evidence["parent_id"] == attempt["marker_id"]
            and evidence["source_sha"] == unit["request_sha"])


def _location_taken(db, attempt, location):
    other = db.attempts.get(location_path=location, columns=("attempt_id",))
    if other and other["attempt_id"] != attempt["attempt_id"]:
        return True
    # Include retained ACKs that have not yet been attached to their attempt.
    return any(row["owner_id"] != attempt["attempt_id"] for row in db.evidence.find(kind="transport_ack", canonical_sha=digest(location.encode()), columns=("owner_id",),
    ))


def retain_group_ack(db: Records, worker, ref, location, http_status):
    unit = owned_unit(db, ref)
    # A late ACK can contradict a proof used to retry. Keep it against its original attempt.
    attempt = db.attempts.require(unit_id=unit["unit_id"], intent_id=ref["intent_id"],
                         attempt_id=ref["attempt_id"], attempt_no=ref["attempt_no"])
    require(attempt["marker_id"] and attempt["marker_id"] == ref.get("marker_id"))
    _send_marker(db, unit, attempt)
    _original_sender(db, worker, unit, attempt, active=False)
    require(location and LOCATION.fullmatch(location) and http_status in (200, 201, 202))
    body = dict(location=location, http_status=http_status)
    conflict = attempt["status"] == "PROVEN_UNSENT"
    retained = None
    for evidence in attempt_proofs(db, attempt):
        if evidence["kind"] in ("proven_unsent", "transport_conflict", "transport_observation"):
            conflict = True
        if evidence["kind"] == "transport_ack" or evidence["usage_key"] == "ack":
            retained = evidence["evidence_id"]
            if not _ack_bound(db, unit, attempt, evidence) or db.doc(retained) != body:
                conflict = True
    if conflict or _location_taken(db, attempt, location):
        return transport_conflict(db, unit, attempt, {"ack": body})
    return retained or db.proof("submission_attempt", attempt["attempt_id"], "ack", "transport_ack",
                                body, attempt["marker_id"], unit["request_sha"], digest(location.encode()))


def accept_group_receipt(db: Records, ref, report_unknown):
    unit = owned_unit(db, ref)
    attempt = original_attempt(db, unit, ref)
    ack = None
    for evidence in attempt_proofs(db, attempt):
        require(evidence["kind"] not in ("transport_conflict", "proven_unsent"))
        if evidence["kind"] == "transport_ack" or evidence["usage_key"] == "ack":
            require(_ack_bound(db, unit, attempt, evidence))
            ack = db.doc(evidence["evidence_id"])
    if ack and attempt["ack_at"] is None:
        ensure_consistent(db, unit)
        now = db.now()
        require(attempt["settled_at"] is None and _send_marker(db, unit, attempt)["observed_at"] <= now)
        db.attempts.update(attempt, status="SUBMITTED", location_path=ack["location"],
                  ack_at=now, receipt=ack)
    elif report_unknown and attempt["marker_id"] and not attempt["location_path"] and attempt["status"] == "SUBMITTING":
        ensure_consistent(db, unit)
        db.attempts.update(attempt, status="UNKNOWN")
        if unit["status"] == "POSTING":
            unit = revise_unit(db, unit, status="OUTCOME_UNKNOWN")
    return unit_packet(db, unit)


def _latest_diagnostic(db: Facts, ref):
    rows = db.evidence.find(project_id=db.project_id, owner_kind="submission_attempt",
                   owner_id=ref["attempt_id"], kind="simulation_diagnostic", parent_id=ref["marker_id"],
                   source_sha=ref["request_sha"], columns=("evidence_id", "usage_key", "bytes_sha"))
    # Evidence is append-only and writers hold the account lock. Order snapshots
    # by their sequence so equal timestamps cannot conceal a change.
    latest = next((row for row in rows if row["usage_key"] == f"diagnostic:{len(rows)}"), None)
    require(not rows or latest)
    return len(rows), latest


def retain_group_diagnostic(db: Records, ref, raw):
    """Save an immutable observation without settling the attempt or releasing its keys."""
    unit = owned_unit(db, ref)
    attempt = original_attempt(db, unit, ref)
    require(attempt["status"] == "SUBMITTED" and not attempt["settled_at"] and attempt["ack_at"]
            and attempt["marker_id"] and attempt["marker_id"] == ref.get("marker_id"), "OPERATION_CONFLICT")
    ensure_consistent(db, unit)
    marker = _send_marker(db, unit, attempt)
    require(marker["observed_at"] <= attempt["ack_at"] <= db.now())
    doc = json.loads(raw)
    validate_diagnostic(db, unit, attempt, doc)
    seq, prior = _latest_diagnostic(db, ref)
    if prior and prior["bytes_sha"] == digest(raw):
        return dict(doc, evidence_id=prior["evidence_id"])
    evidence = db.proof(
        "submission_attempt", attempt["attempt_id"], f"diagnostic:{seq + 1}", "simulation_diagnostic", raw,
        attempt["marker_id"], unit["request_sha"], marker["canonical_sha"],
        metadata={"binding": marker["provenance"]["binding"]},
    )
    return dict(doc, evidence_id=evidence)


def pending_diagnostic(db: Facts, packet):
    if packet["attempt_status"] != "SUBMITTED":
        return None
    _, latest = _latest_diagnostic(db, packet)
    if latest:
        return dict(db.doc(latest["evidence_id"]), evidence_id=latest["evidence_id"])
    return None


def settle_group(db: Records, ref, raw):
    unit = owned_unit(db, ref)
    attempt = original_attempt(db, unit, ref)
    doc = json.loads(raw)
    aid, outcome = attempt["attempt_id"], doc["outcome"]
    if attempt["settled_at"]:
        require(attempt["status"] == outcome and db.evidence.exists(owner_id=aid,
                                                            kind="terminal_observation", bytes_sha=digest(raw)))
        return unit_packet(db, unit)
    validate_terminal(db, unit, attempt, doc)
    manifest = submission_manifest(db, unit["unit_id"])
    observation = db.proof("submission_attempt", aid, "observations", "terminal_observation",
                           raw, attempt["marker_id"], unit["request_sha"], manifest)
    terminal = dict(post_binding(db, attempt["platform_request_id"]), attempt_id=aid, marker_id=attempt["marker_id"],
                    resume_url=attempt["location_path"], parent_status=doc["parent_status"],
                    children=doc["children"], members=doc["members"])
    proof = db.proof("submission_attempt", aid, "terminal",
                     "simulation_complete" if outcome == "COMPLETE" else "terminal_failure",
                     terminal, attempt["platform_request_id"], unit["request_sha"], manifest,
                     "simulation_terminal_v1", {"observation_id": observation})
    return unit_packet(db, settle_attempt(db, unit, attempt, outcome, proof))


def _dispatch_evidence(db, run, unit):
    proof = db.evidence.get(project_id=db.project_id, owner_kind="unit", owner_id=unit["unit_id"],
                   kind="simulation_inputs", usage_key="group", bytes_sha=unit["group_sha"])
    if not proof or (not run["parent_research_id"] and proof["evidence_id"] != unit["inputs_id"]):
        return None
    keys = dict(research_id=unit["research_id"], batch_id=unit["batch_id"], stream_kind="execution")
    first = db.events.get(proof_id=proof["parent_id"], **keys)
    if first and first["dispatch_id"] and db.events.exists(dispatch_id=unit["dispatch_id"], **keys):
        return dict(published=first["dispatch_id"], current=unit["dispatch_id"])
    return None


def _tag_attempt(db, result):
    return db.evidence.get(project_id=db.project_id, owner_kind="result", owner_id=result["result_id"],
                  usage_key="tag_attempt", kind="tag_attempt", parent_id=result["readback_id"])


def _result_packet(db, result, key_sha):
    tag = _tag_attempt(db, result)
    reviews = db.reviews.find(result_id=result["result_id"],
                      columns=("review_no", "review_id", "candidate_status", "preferred_status"))
    latest = max(reviews, key=lambda h: h["review_no"], default=None)
    return {
        **{k: result[k] for k in ("result_id", "alpha_id", "member_no", "unit_id", "attempt_id",
                                  "readback_id", "tag_receipt_id")},
        "key_sha": key_sha, "tag_attempt": db.doc(tag["evidence_id"]) if tag else None,
        "required_tags": db.doc(result["tag_receipt_id"])["requested"] if result["tag_receipt_id"] else None,
        "review": {k: v for k, v in latest.items() if k != "review_no"} if latest else None,
    }


def read_group(db: Facts, rid, gkey):
    run = visible_run(db, research_id=rid, project_id=db.project_id)
    unit = db.intents.get(research_id=rid, group_key=gkey)
    if not run or not unit:
        return None
    uid, bid, readback = unit["unit_id"], unit["batch_id"], unit["readback_id"]
    batch = db.batches.require(batch_id=bid, research_id=rid)
    branch = db.branches.get(batch_id=bid, branch_id=unit["branch_id"]) if unit["branch_id"] else None
    packet = unit_packet(db, unit)
    observation = None
    if packet["attempt_id"]:
        observation = db.evidence.get(owner_kind="submission_attempt", owner_id=packet["attempt_id"],
                             kind="terminal_observation")
    receipt = db.evidence.require(evidence_id=readback) if readback else None
    abandoned = unit["status"] in ("BLOCKED", "CANCELLED_UNSENT") and any(
        pos["unit_id"] == uid and pos["batch_id"] == bid and pos["research_id"] == rid
        for pos in disposed_positions(db, run["task_id"])
    )
    peers = None
    if unit["kind"] == "regular" and batch["case_id"] is not None:
        scope = (rid, batch["case_id"])
        peers = sorted({row["alpha_id"] for row in case_results(db, [scope])[scope]})
    results = []
    if readback:
        keys = {m["member_no"]: m["key_sha"] for m in members(db, uid)}
        rows = db.results.find(unit_id=uid, project_id=db.project_id)
        results = [_result_packet(db, row, keys[row["member_no"]]) for row in sorted(rows, key=lambda x: x["member_no"])]
    return {
        **packet, "group": unit_group(db, unit), "effective_type": unit["effective_type"],
        "dispatch_evidence": _dispatch_evidence(db, run, unit), "batch_revision": batch["revision"],
        "abandoned": abandoned, "branch_id": unit["branch_id"], "ppa": unit["kind"] == "regular" and bool(run["ppa"]),
        "history_rejection_id": history_rejection_id(db, unit), "pending_diagnostic": pending_diagnostic(db, packet),
        "observation": db.doc(observation["evidence_id"]) if observation else None,
        "receipt_sha256": receipt["bytes_sha"] if receipt else None, "readback": db.doc(readback) if readback else None,
        "parts": attribution_parts(db, readback) if readback else [],
        "source_checked": bool(branch and branch["aftercheck_id"]), "case_peers": peers, "results": results,
    }


def commit_group_results(db: Records, ref, raw):
    unit = owned_unit(db, ref)
    attempt = original_attempt(db, unit, ref)
    if unit["status"] == "READ_BACK":
        require(db.evidence.exists(evidence_id=unit["readback_id"], bytes_sha=digest(raw)))
        return unit_packet(db, unit)
    require(unit["status"] == "RESPONSE_RECEIVED" and attempt["status"] == "COMPLETE")
    run = db.runs.require(project_id=db.project_id, research_id=unit["research_id"])
    doc = json.loads(raw)
    require(isinstance(doc["details"], list) and isinstance(doc["members"], list)
            and len(doc["details"]) == len(doc["members"]) == unit["member_count"])
    source = db.evidence.require(project_id=db.project_id, owner_kind="submission_attempt",
                        owner_id=attempt["attempt_id"], kind="terminal_observation")
    observation = db.doc(source["evidence_id"])
    definition = dict(group=unit_group(db, unit), observation=observation)
    proof = db.proof("intent", unit["intent_id"], "readback", "readback", raw,
                     attempt["settlement_id"], unit["request_sha"], submission_manifest(db, unit["unit_id"]))
    for idx, (member, detail, expr) in enumerate(zip(doc["members"], doc["details"], members(db, unit["unit_id"]),
                                                      strict=True)):
        alpha = observation["alpha_ids"][idx]
        require(alpha and alpha != run["source_alpha_id"] and expr["key_sha"] == observation["members"][idx]["key_sha"])
        verify_definition(detail, alpha, member_payload(definition, idx, alpha))
        metrics = readback_metrics(detail)
        expected = dict(member_no=idx + 1, key_sha=expr["key_sha"], alpha_id=alpha,
                        alpha_type=unit["effective_type"], metrics=metrics)
        require(encoded(member) == encoded(expected))
        db.results.add(result_id=str(uuid4()), project_id=db.project_id, research_id=unit["research_id"],
                  unit_id=unit["unit_id"], attempt_id=attempt["attempt_id"], member_no=idx + 1, alpha_id=alpha,
                  readback_id=proof, verified_at=db.now(), **metrics)
    unit = revise_unit(db, unit, status="READ_BACK", readback_id=proof)
    if unit["kind"] in ("regular", "diagnostic"):
        register_history(db, unit, "WORKSPACE:" + run["workspace_id"], proof)
    return unit_packet(db, unit)


def _tag_result(db, unit, doc):
    require(unit["status"] == "READ_BACK" and unit["effective_type"] == "REGULAR"
            and unit["readback_id"] == doc["readback_id"])
    require(isinstance(doc["requested"], list) and doc["requested"])
    return db.results.require(project_id=db.project_id, unit_id=unit["unit_id"], alpha_id=doc["id"],
                      readback_id=unit["readback_id"], member_no=doc["member_no"])


def _authorize_tag(db, worker, unit, result):
    run = authorized_run(db, worker, "tag", unit["batch_id"], unit["intent_id"])
    require(run["research_id"] == unit["research_id"])
    launch = db.launches.require(launch_id=worker["launch_id"])
    require(recovery_step_permitted(db, launch, run["research_id"], "tag", unit["unit_id"], result["member_no"]))


def begin_group_tags(db: Records, worker, ref, raw):
    unit = owned_unit(db, ref)
    doc = json.loads(raw)
    result = _tag_result(db, unit, doc)
    _authorize_tag(db, worker, unit, result)
    require(not result["tag_receipt_id"] and doc["version"] and isinstance(doc["merged"], list)
            and isinstance(doc["before"], list) and set(doc["merged"]).issuperset(doc["before"] + doc["requested"]))
    prior = _tag_attempt(db, result)
    if prior:
        return dict(new_attempt=False, attempt_id=prior["evidence_id"])
    unresolved = [r["result_id"] for r in db.results.find(alpha_id=result["alpha_id"],
                                                  tag_receipt_id=None, columns=("result_id",))]
    require(not db.evidence.exists(owner_kind="result", owner_id=unresolved, kind="tag_attempt"))
    require(capacity_valid(db), "CAPACITY_WAIT")
    ticket = db.proof("result", result["result_id"], "tag_attempt", "tag_attempt", raw, result["readback_id"],
                      unit["group_sha"], protocol="tag_attempt_v1",
                      metadata=dict(launch_id=worker["launch_id"], execution_id=worker["execution_id"]))
    return dict(new_attempt=True, attempt_id=ticket)


def record_group_tags(db: Records, ref, raw):
    unit = owned_unit(db, ref)
    doc = json.loads(raw)
    worker = ref["worker"]
    result = _tag_result(db, unit, doc)
    require(isinstance(doc["tags"], list) and set(doc["tags"]).issuperset(doc["requested"]))
    ticket = _tag_attempt(db, result)
    if ticket:
        require(set(doc["tags"]).issuperset(db.doc(ticket["evidence_id"])["merged"]))
    original = (ticket and ticket["provenance"]["launch_id"] == worker["launch_id"]
                and db.launches.exists(launch_id=worker["launch_id"], task_id=worker["task_id"],
                              lease_token=worker["lease"], execution_id=worker["execution_id"]))
    if not original:
        _authorize_tag(db, worker, unit, result)
    if result["tag_receipt_id"]:
        require(db.doc(result["tag_receipt_id"]) == doc)
    else:
        proof = db.proof("result", result["result_id"], "tags", "provenance_tag", raw, result["readback_id"],
                         protocol="provenance_tag_v1", metadata={"attempt_id": ticket["evidence_id"] if ticket else None})
        db.results.update(result, tag_receipt_id=proof)
    return unit_packet(db, unit)
