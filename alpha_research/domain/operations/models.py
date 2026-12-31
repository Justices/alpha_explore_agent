"""Reserve one model turn, retain original bytes, and adopt verified attribution separately."""

import json
from dataclasses import dataclass
from operator import itemgetter
from uuid import uuid4

from alpha_research.domain.profile_build import MODEL_TASK
from alpha_research.domain.profile_semantic_schema import TASKS

from .access import authorized_run
from .batch_facts import attribution_parts, dataset_review_context, dataset_review_manifest, require_batch_dispatch
from .capacity import ensure_capacity
from .common import Facts, Records, digest, encoded, instant, require, wire


_TICKET_FIELDS = ("call_id", "research_id", "batch_id", "launch_id", "position_key", "session_id",
                  "call_task", "invocation_sha", "status", "reservation_no")
_PROFILE_TASKS = {
    "dataset_taxonomy": MODEL_TASK, "field_taxonomy": MODEL_TASK,
    **{entity + "_semantics": action for entity, action in TASKS.items()},
    "research_directions": "discover_research_directions_v2",
    "research_patterns": "discover_research_patterns_v1",
}
_BATCH_TASKS = {
    "super": ("construct_super", "review_native_signal"),
    "optimization": ("optimize_alpha", "review_native_signal"),
}


def call_ticket(call, is_new=False):
    return {**{k: call[k] for k in _TICKET_FIELDS}, "new_reservation": is_new}


def retain_knowledge_pack(db: Records, raw):
    pack = json.loads(raw)
    require(isinstance(pack, dict))
    key = digest(raw)
    identity = dict(project_id=db.project_id, owner_kind="knowledge_pack", owner_id=key, usage_key="original")
    saved = db.one("research_evidence", **identity)
    if saved:
        require(saved["bytes_sha"] == key)
        return saved["evidence_id"]
    retention = "execution:" + db.project_id
    db.blob(retention, raw)
    proof = str(uuid4())
    db.insert("research_evidence", **identity, evidence_id=proof, kind="knowledge_pack",
              contract="knowledge_pack_v1", retention_key=retention, bytes_sha=key, observed_at=db.now(),
              provenance={"issuer": "task_service_v1"}, canonical_sha=key, selection_mode="MEMBERS",
              source_count=len(pack), member_count=len(pack))
    for index, name in enumerate(sorted(pack), 1):
        db.insert("evidence_member", evidence_id=proof, member_key=name, member_pos=index,
                  member_count=len(pack), source_ordinal=index, definition_sha=digest(encoded(pack[name])))
    return proof


@dataclass(frozen=True)
class _CallScope:
    dataset: str | None
    parent: str | None
    readback: str | None = None
    item: dict | None = None
    batch: dict | None = None


def _resolve_scope(db, run, worker, identity, context, dispatch):
    rid = run["research_id"]
    bid, action, position = identity.get("batch_id"), identity["call_task"], identity["position_key"]
    if run["mode"] == "profile":
        item = db.require("research_item", research_id=rid, item_id=identity["item_id"],
                          position_key=position, input_sha=identity["context_sha"])
        target = db.require("plan_target", plan_id=run["plan_id"], target_id=item["target_id"],
                            input_id=item["input_id"])
        return _CallScope(target["dataset_id"], item["input_id"], item=item)
    if action == "review_dataset_results":
        require(run["mode"] == "campaign" and bid is None)
        dataset = db.require("dataset_subtask", research_id=rid, dataset_id=context["dataset_id"])
        sub = dataset["subtask_id"]
        require(position == "dataset-review:" + sub)
        manifest = dataset_review_manifest(db, rid, sub)
        expected = dataset_review_context(db, rid, sub, manifest)
        require(expected["sources"] and wire(expected) == context)
        proof = db.require("research_evidence", project_id=db.project_id, owner_kind="subtask",
                           owner_id=sub, kind="dataset_review", usage_key="review")
        require(db.doc(proof["evidence_id"]) == manifest)
        return _CallScope(dataset["dataset_id"], proof["evidence_id"])
    if bid is None:
        require(run["workflow"] == "regular" and action == "select_scope")
        return _CallScope(None, run["request_id"])
    batch = db.require("research_batch", research_id=rid, batch_id=bid)
    dataset = None
    if batch["case_id"] is not None:
        dataset = db.require("case_scope", research_id=rid, case_id=batch["case_id"])["dataset_id"]
    if batch["subtask_id"] is not None:
        require(db.exists("dataset_subtask", research_id=rid, subtask_id=batch["subtask_id"], dataset_id=dataset))
    if action == "attribute_results":
        require(dataset and context.get("part", {}).get("readback_id"))
        readback = context["part"]["readback_id"]
        return _CallScope(dataset, readback, readback=readback, batch=batch)
    require(batch["status"] == "running" and dispatch)
    events = db.rows("research_event", research_id=rid, batch_id=bid, stream_kind="execution")
    latest = max((ev for ev in events if ev["dispatch_id"]), key=itemgetter("seq"), default=None)
    require(latest and latest["dispatch_id"] == dispatch and latest["execution_id"] == worker["execution_id"]
            and latest["launch_id"] == worker["launch_id"])
    return _CallScope(dataset, latest["proof_id"], batch=batch)


def _require_attribution(db, run, worker, scope, position, context):
    batch = scope.batch
    require(run["mode"] in ("case", "campaign", "batch") and batch["status"] in ("running", "pending", "completed"))
    require(batch["attribution_status"] != "complete")
    events = db.rows("research_event", stream_kind="attribution", stream_id=scope.readback)
    require(not any(e["operation_id"] == position or e["kind"] == "attribution.complete" for e in events))
    launch = db.require("task_execution", launch_id=worker["launch_id"])
    if launch["command_kind"] == "attribution":
        require(batch["status"] == "completed" and batch["attribution_status"] in ("pending", "unresolved"))
    require(db.exists("simulation_intent", research_id=run["research_id"], batch_id=batch["batch_id"],
                      readback_id=scope.readback, status="READ_BACK", kind="regular"))
    require(any(x["position_key"] == position and context["part"] == x["manifest"]
                for x in attribution_parts(db, scope.readback)))


def _require_profile(db, run, identity, item, number, calls):
    require(identity.get("batch_id") is None and item["kind"] == "profile"
            and item["action"] == "BUILD" and item["status"] == "INPUT_FROZEN")
    require(_PROFILE_TASKS.get(item["stage"]) == identity["call_task"])
    plan = db.require("research_plan", plan_id=run["plan_id"], profile_task_id=run["task_id"], allow_model_call=True)
    require(number <= plan["profile_call_limit"])
    require(all(c["status"] == "OK" and c["token_in"] is not None and c["token_out"] is not None for c in calls))
    usage = db.rows("model_usage", research_id=run["research_id"], columns=("effective_in", "effective_out"))
    require(sum(u["effective_in"] + u["effective_out"] for u in usage) < plan["profile_token_limit"])


def _admit_turn(db, run, worker, identity, context, scope):
    rid, mode = run["research_id"], run["mode"]
    require(mode != "field_prestudy")
    require((scope.readback is not None) == (identity["call_task"] == "attribute_results"))
    ensure_capacity(db)
    calls = db.rows("model_call", research_id=rid, columns=(
        "status", "role_name", "backend", "backend_sha", "launch_id", "dataset_id",
        "reservation_no", "token_in", "token_out"))
    number = 1 + max((c["reservation_no"] for c in calls), default=0)
    if scope.item:
        _require_profile(db, run, identity, scope.item, number, calls)
    elif scope.readback:
        _require_attribution(db, run, worker, scope, identity["position_key"], context)
    elif scope.batch:
        allowed = _BATCH_TASKS.get(mode, ("select_scope", "construct_batch", "review_signal_expressions"))
        require(identity["call_task"] in allowed)
        require_batch_dispatch(db, rid, scope.batch["batch_id"], worker["launch_id"])
    for call in calls:
        require(call["status"] != "UNKNOWN")
        if call["role_name"] == identity["role"]:
            require(call["backend"] == identity["backend"] and call["backend_sha"] == identity["backend_sha"])
        if call["status"] == "IN_FLIGHT":
            require(mode == "campaign" and call["launch_id"] == worker["launch_id"]
                    and scope.dataset and call["dataset_id"] and scope.dataset != call["dataset_id"])
    return number


def _context_proof(db, scope, call_id, raw, invocation):
    if scope.item:
        item = scope.item
        return db.proof("item", item["item_id"], "context", "profile_context",
                        raw, scope.parent, item["item_sha"], item["input_sha"])
    if scope.readback:
        return db.proof("model_call", call_id, "context", "attribution_context",
                        raw, scope.readback, invocation, protocol="attribution_part_v1")
    return db.proof("model_call", call_id, "context", "model_context", raw, scope.parent, invocation)


def reserve_model_decision(db: Records, worker, request_bytes, context_bytes, dispatch, pack_bytes=None):
    identity, context = json.loads(request_bytes), json.loads(context_bytes)
    require(isinstance(identity, dict) and isinstance(context, dict))
    bid, action, position = identity.get("batch_id"), identity.get("call_task"), identity.get("position_key")
    require(action and position and position.strip())
    purpose = "attribution" if action == "attribute_results" else "model"
    run = authorized_run(db, worker, purpose, bid)
    rid = run["research_id"]
    require(identity["research_id"] == rid and identity["business_research_id"] == run["business_research_id"])
    require(identity.get("knowledge_pack_ref") == (digest(pack_bytes) if pack_bytes is not None else None))
    require(context.get("knowledge_pack") == (json.loads(pack_bytes) if pack_bytes is not None else None))
    require(identity["context_sha"] == digest(context_bytes))
    task = db.require("research_task", task_id=run["task_id"], project_id=db.project_id)
    config = identity["configuration_sha"]
    require(config and (task["configuration_sha"] == config or (
        task["workflow"] == "optimization" and db.doc(task["configuration_id"]).get("configuration_sha") == config)))
    scope = _resolve_scope(db, run, worker, identity, context, dispatch)
    require(identity.get("campaign_dataset_id") == (scope.dataset if run["mode"] == "campaign" else None))
    require(scope.dataset is None or context.get("dataset_id") in (None, scope.dataset))

    invocation = digest(request_bytes)
    saved = db.rows("model_call", research_id=rid, position_key=position)
    if saved:
        call = max(saved, key=itemgetter("attempt_no"))
        require(call["invocation_sha"] == invocation and call["batch_id"] == bid and call["call_task"] == action)
        return call_ticket(call)
    number = _admit_turn(db, run, worker, identity, context, scope)
    call_id, permit = uuid4().hex, str(uuid4())
    context_id = _context_proof(db, scope, call_id, context_bytes, invocation)
    pack = retain_knowledge_pack(db, pack_bytes) if pack_bytes is not None else None
    info = {"dispatch_id": dispatch, "identity": identity, "pack_id": pack, "delivery_sha": digest(permit.encode())}
    call = db.insert(
        "model_call", call_id=call_id, research_id=rid, batch_id=bid, session_id=identity.get("session_id"),
        role_name=identity["role"], position_key=position, attempt_no=1, invocation_sha=invocation,
        route_sha=identity["route_sha"], backend_sha=identity["backend_sha"], context_id=context_id,
        status="IN_FLIGHT", session_info=info, reserved_at=db.now(), call_task=action, dataset_id=scope.dataset,
        backend=identity["backend"], reservation_no=number, launch_id=worker["launch_id"],
        readback_id=scope.readback, item_id=scope.item["item_id"] if scope.item else None,
    )
    return dict(call_ticket(call, True), delivery_permit=permit)


def match_model_call(db: Facts, ticket):
    call = db.require("model_call", call_id=ticket["call_id"])
    require(db.exists("research_run", research_id=call["research_id"], project_id=db.project_id))
    mutable = {"new_reservation", "status"}
    require({k: v for k, v in ticket.items() if k not in mutable} ==
            {k: call[k] for k in _TICKET_FIELDS if k not in mutable})
    info = call["session_info"]
    proof = db.require("research_evidence", project_id=db.project_id, evidence_id=call["context_id"],
                       usage_key="context", bytes_sha=info["identity"]["context_sha"])
    if call["item_id"]:
        require(proof["kind"] == "profile_context" and proof["owner_kind"] == "item"
                and proof["owner_id"] == call["item_id"])
    else:
        require(proof["owner_kind"] == "model_call" and proof["owner_id"] == call["call_id"]
                and proof["source_sha"] == call["invocation_sha"])
        if call["readback_id"]:
            require(proof["kind"] == "attribution_context" and proof["parent_id"] == call["readback_id"])
        else:
            require(proof["kind"] == "model_context")
            if call["batch_id"]:
                require(db.exists("research_event", proof_id=proof["parent_id"], launch_id=call["launch_id"],
                                  batch_id=call["batch_id"], dispatch_id=info["dispatch_id"]))
    return call


def _validate_delivery(call, ticket, payload, audit):
    permit = ticket.get("delivery_permit")
    require(payload == {"status": "error", "error_code": "NOT_DISPATCHED"})
    require(audit.get("contract") == "local_delivery_v1" and audit.get("launch_id") == call["launch_id"]
            and audit.get("position_key") == call["position_key"] and audit.get("reason") == "delivery_guard_closed")
    instant(audit.get("closed_at"))
    require(ticket.get("new_reservation") is True and isinstance(permit, str)
            and digest(permit.encode()) == call["session_info"]["delivery_sha"])


def settle_model_decision(db: Records, ticket, response_bytes, audit_bytes):
    call = match_model_call(db, {k: v for k, v in ticket.items() if k != "delivery_permit"})
    payload = json.loads(response_bytes) if response_bytes is not None else {}
    audit = json.loads(audit_bytes)
    require(isinstance(payload, dict) and isinstance(audit, dict))
    local = payload.get("error_code") == "NOT_DISPATCHED"
    if local or "delivery_permit" in ticket or "contract" in audit:
        _validate_delivery(call, ticket, payload, audit)
    if call["status"] != "IN_FLIGHT":
        require(db.raw(call["audit_id"]) == audit_bytes)
        require((db.raw(call["response_id"]) if call["response_id"] else None) == response_bytes)
        return call_ticket(call)

    status = audit.get("status")
    require(status in ("OK", "ERROR", "UNKNOWN"))
    require(audit.get("call_id") == call["call_id"] and audit.get("invocation_sha") == call["invocation_sha"])
    require((response_bytes is None) == (status == "UNKNOWN"))
    require((status == "UNKNOWN") == (audit.get("unknown_reason") is not None))
    require(audit.get("response_sha") == (digest(response_bytes) if response_bytes is not None else None))
    if status == "UNKNOWN":
        require(len(audit["unknown_reason"].strip()) >= 8)
    else:
        require(payload.get("status") == status.lower())
        if status == "OK":
            require(isinstance(payload.get("result"), dict))
        else:
            require(isinstance(payload.get("error_code"), str) and payload["error_code"].strip())
    for count in (payload.get("token_in"), payload.get("token_out"), audit.get("duration_ms")):
        require(count is None or type(count) is int and count >= 0)
    require(call["thread_id"] is None or call["thread_id"] == payload.get("thread_id"))
    response_id = None
    if response_bytes is not None:
        response_id = db.proof("model_call", call["call_id"], "response", "model_response", response_bytes,
                               call["context_id"], call["invocation_sha"], digest(response_bytes))
    info = call["session_info"]
    metadata = ({"issuer": "local_delivery_v1", "delivery_sha": info["delivery_sha"]} if local else
                {"thread_id": payload.get("thread_id"), "provider": info["identity"].get("provider")})
    audit_id = db.proof("model_call", call["call_id"], "audit", "model_audit", audit_bytes,
                        response_id or call["context_id"], call["invocation_sha"], digest(audit_bytes),
                        metadata=metadata)
    settled = db.update(
        "model_call", call, status=status, response_id=response_id, audit_id=audit_id,
        settled_at=db.now() if status != "UNKNOWN" else None, token_in=payload.get("token_in"),
        token_out=payload.get("token_out"), reported_model=payload.get("reported_model"),
        thread_id=payload.get("thread_id"), duration_ms=audit.get("duration_ms"),
        error_code=payload.get("error_code"), unknown_reason=audit.get("unknown_reason"),
        receipt=payload.get("receipt", {}),
    )
    return call_ticket(settled)


def read_model_decision(db: Facts, ticket):
    call = match_model_call(db, ticket)
    result = {"ticket": call_ticket(call)}
    for kind, parent in (("audit", call["response_id"] or call["context_id"]), ("response", call["context_id"])):
        ref = call[kind + "_id"]
        data = checksum = None
        if ref is not None:
            proof = db.require("research_evidence", project_id=db.project_id, evidence_id=ref,
                               kind="model_" + kind, owner_kind="model_call", owner_id=call["call_id"],
                               source_sha=call["invocation_sha"], parent_id=parent)
            data, checksum = db.raw(ref), proof["bytes_sha"]
            require(data and digest(data) == checksum)
            if kind == "response":
                require(result["audit"] and result["audit"]["response_sha"] == checksum)
        result[kind + "_text"] = data.decode("utf-8") if data else None
        result[kind + "_sha"] = checksum
        result[kind] = json.loads(data) if data else None
    return result


def lookup_model_ticket(db: Facts, rid, pos):
    if not db.exists("research_run", project_id=db.project_id, research_id=rid):
        return None
    calls = db.rows("model_call", research_id=rid, position_key=pos)
    latest = max((c for c in calls if "dispatch_id" in c["session_info"]), key=itemgetter("attempt_no"), default=None)
    return call_ticket(latest) if latest else None


def profile_decision(db: Facts, tid, pos, expected):
    run = db.one("research_run", project_id=db.project_id, task_id=tid, mode="profile", deleted_at=None)
    if run:
        rid = run["research_id"]
        item = db.one("research_item", research_id=rid, position_key=pos)
        if item:
            call = db.one("model_call", research_id=rid, item_id=item["item_id"], position_key=pos,
                          invocation_sha=expected)
            if call:
                return read_model_decision(db, call_ticket(call))


def task_model_totals(db: Facts, tid):
    runs = db.rows("visible_run", project_id=db.project_id, task_id=tid, columns=("research_id",))
    if not runs:
        return None
    calls = db.rows("model_usage", research_id=[r["research_id"] for r in runs])
    inputs = [u["effective_in"] for u in calls if u["effective_in"] is not None]
    outputs = [u["effective_out"] for u in calls if u["effective_out"] is not None]
    return {
        "calls": len(calls), "in_flight": sum(u["status"] == "IN_FLIGHT" for u in calls),
        "unknown": sum(u["status"] == "UNKNOWN" for u in calls),
        "failed": sum(u["status"] == "ERROR" for u in calls),
        "reported_input": sum(inputs) if inputs else None, "reported_output": sum(outputs) if outputs else None,
        "incomplete_usage": sum(u["effective_in"] is None or u["effective_out"] is None for u in calls),
    }


def adopt_attribution(db: Records, ticket):
    call = match_model_call(db, ticket)
    rid, readback = call["research_id"], call["readback_id"]
    require(readback and call["call_task"] == "attribute_results" and call["status"] == "OK")
    run = db.require("research_run", research_id=rid, project_id=db.project_id)
    launch = db.require("task_execution", launch_id=call["launch_id"], task_id=run["task_id"])
    require(launch["research_id"] in (rid, run["parent_research_id"]) and launch["execution_id"])
    parts = attribution_parts(db, readback)
    part = next((p for p in parts if p["position_key"] == call["position_key"]), None)
    require(part and db.doc(call["context_id"])["part"] == part["manifest"])
    events = db.rows("research_event", stream_kind="attribution", stream_id=readback)
    answer = {"part": part["manifest"], "adopted": True}
    if any(e["call_id"] == call["call_id"] for e in events):
        return answer
    previous = max(events, key=itemgetter("seq"), default={})
    number = part["part_no"]
    require(previous.get("kind") != "attribution.complete" and number == previous.get("seq", 0) + 1)
    response = read_model_decision(db, ticket)["response"]
    require(response and response["status"] == "ok")
    summary = response["result"].get("summary")
    require(isinstance(summary, str) and summary.strip())
    document = {"part": part["manifest"], "response_id": call["response_id"],
                "audit_id": call["audit_id"], "summary": summary}
    raw = encoded(document)
    proof = db.proof("model_call", call["call_id"], "adoption", "attribution_result", raw,
                     readback, call["invocation_sha"], protocol="attribution_part_v1")
    now = db.now()
    require(now >= call["settled_at"] and (not previous or now >= previous["occurred_at"]))
    db.insert(
        "research_event", event_id=str(uuid4()), execution_id=launch["execution_id"], batch_id=call["batch_id"],
        stream_kind="attribution", stream_id=readback, seq=number, task_id=launch["task_id"],
        kind="attribution.complete" if number == len(parts) else "attribution.part", launch_id=call["launch_id"],
        research_id=rid, call_id=call["call_id"], operation_id=call["position_key"], proof_id=proof,
        occurred_at=now, previous_sha=previous.get("event_sha"), event_sha=digest(raw), details=document,
    )
    return answer


def model_receipt(db: Records, tid, requested, reason):
    call = db.require("model_call", call_id=requested)
    require(db.exists("visible_run", project_id=db.project_id, task_id=tid, research_id=call["research_id"]))
    ticket = call_ticket(call)
    if reason is not None:
        require(8 <= len(reason.strip()) <= 1000)
        launch = db.require("task_execution", task_id=tid, launch_id=call["launch_id"])
        require(launch["closed_at"] is not None)
        audit = {"call_id": call["call_id"], "invocation_sha": call["invocation_sha"],
                 "status": "UNKNOWN", "unknown_reason": reason}
        ticket = settle_model_decision(db, ticket, None, encoded(audit))
    read_model_decision(db, ticket)
    return ticket
