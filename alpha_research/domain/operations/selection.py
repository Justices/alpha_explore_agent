"""Adopt a measured Dataset review and admit at most its one authorized optimization."""

from operator import itemgetter
from uuid import uuid4

from .access import authorized_run
from .batch_facts import (
    Schedule, attribution_parts, batch_view, batch_views, campaign_is_continuous,
    dataset_review_context, dataset_review_manifest,
)
from .boundaries import research_boundary
from .common import Records, require, wire
from .recovery_scope import authorized_child_target


def _review(db, sub):
    return db.require("research_evidence", project_id=db.project_id, owner_kind="subtask",
                      owner_id=sub, kind="dataset_review", usage_key="review")


def _decision(db, rid, position, context):
    if not context["eligible_sources"]:
        return None, {"selection": None, "selection_reason": "NO_MEASURED_SOURCE"}
    calls = db.rows("model_call", research_id=rid, position_key=position, call_task="review_dataset_results",
                    batch_id=None, status="OK", dataset_id=context["dataset_id"])
    for call in sorted(calls, key=itemgetter("attempt_no"), reverse=True):
        if db.doc(call["context_id"]) != context:
            continue
        result = db.doc(call["response_id"])["result"]
        require("selection" in result and (result["selection"] is None or isinstance(result["selection"], str)))
        for key in ("summary", "selection_reason"):
            require(isinstance(result.get(key), str) and result[key].strip())
        return call["call_id"], result
    return None, None


def _selection(sources, result):
    selected = result["selection"]
    reason = result["selection_reason"].strip()
    chosen = None
    if selected is not None:
        matches = [s for s in sources if s["eligible"] and selected in (s["result_id"], s["alpha_id"])]
        require(len(matches) == 1)
        chosen = matches[0]
    others = []
    reasons = result.get("unselected_reasons") or {}
    require(isinstance(reasons, dict))
    for source in sources:
        if source == chosen:
            continue
        if not source["eligible"]:
            why = "NO_MEASURED_SOURCE"
        else:
            why = next((v.strip() for v in (reasons.get(source["result_id"]), reasons.get(source["alpha_id"]))
                        if isinstance(v, str) and v.strip()), None)
            require(why or chosen is None)
        others.append(dict(source, reason=why or reason))
    return chosen, others


def _branch(chosen, request, stop):
    if not chosen:
        return "not_selected"
    if request.get("optimize_selected") is not True:
        return "not_authorized"
    if stop:
        return "goal_reached" if stop["reason_code"] == "GOAL_REACHED" else "budget_exhausted"
    return "authorized"


def dataset_selection(db: Records, worker, bid):
    run = authorized_run(db, worker, "settle", bid)
    rid = run["research_id"]
    batch = db.require("research_batch", research_id=rid, batch_id=bid, status="completed")
    sub = batch["subtask_id"]
    proof = _review(db, sub)["evidence_id"]
    saved = db.one("research_evidence", project_id=db.project_id, owner_kind="subtask", owner_id=sub,
                   usage_key="selection", kind="dataset_selection", parent_id=proof)
    if saved:
        decision = db.doc(saved["evidence_id"])
    else:
        stop = research_boundary(db, run, worker["launch_id"], "dataset:" + sub)
        context = wire(dataset_review_context(db, rid, sub, db.doc(proof)))
        position = "dataset-review:" + sub
        call_id, result = _decision(db, rid, position, context)
        if result is None:
            return {"context": context, "position": position}
        chosen, others = _selection(context["sources"], result)
        reason = result["selection_reason"].strip()
        decision = {
            "dataset_id": context["dataset_id"], "subtask_id": sub, "manifest_id": proof,
            "call_id": call_id, "summary": result.get("summary", reason), "selection": chosen,
            "selection_reason": reason, "branch": _branch(chosen, db.doc(run["request_id"]), stop),
            "unselected": others,
        }
        db.proof("subtask", sub, "selection", "dataset_selection", decision, proof)
    child = db.one("research_run", parent_research_id=rid, parent_subtask_id=sub)
    batches = []
    if child:
        schedule = Schedule(db, child)
        batches = batch_views(db, schedule, schedule.positions)
    return {"decision": decision, "child_status": child["status"] if child else None, "child_batches": batches}


def recovery_child(db: Records, worker, bid):
    launch = db.require("task_execution", task_id=worker["task_id"], launch_id=worker["launch_id"],
                        research_id=worker["research_id"], command_kind="batch", target_ref=bid)
    child = authorized_child_target(db, launch)
    if not child:
        return {}
    run = authorized_run(db, dict(worker, research_id=child), "dispatch", bid)
    batch = db.require("research_batch", research_id=child, batch_id=bid)
    return {"research_id": child, "business": run["business_research_id"],
            "source_alpha_id": run["source_alpha_id"], "batch": batch_view(db, batch)}


def _child_proof(db, rid, sub, source, unit):
    manifest = dataset_review_manifest(db, rid, sub)
    require(db.doc(_review(db, sub)["evidence_id"]) == manifest)
    proof = db.proof("subtask", sub, source["result_id"], "dataset_review", manifest,
                     source["readback_id"], unit["settings_sha"])
    timestamp = db.require("research_evidence", evidence_id=proof)["observed_at"]
    require(source["verified_at"] <= timestamp <= db.now())
    batches = db.rows("research_batch", research_id=rid, subtask_id=sub)
    require(all(b["settled_at"] <= timestamp for b in batches))
    events = db.rows("research_event", research_id=rid, stream_kind="attribution",
                     batch_id=[b["batch_id"] for b in batches if b["status"] == "completed"])
    require(all(e["occurred_at"] <= timestamp for e in events))
    return proof


def open_child(db: Records, worker, bid, chosen, business_id, iterations):
    run = authorized_run(db, worker, "batch", bid)
    rid = run["research_id"]
    require(run["mode"] == "campaign" and iterations == 1 and not campaign_is_continuous(db, rid))
    require(db.doc(run["request_id"]).get("optimize_selected") is True)
    batch = db.require("research_batch", research_id=rid, batch_id=bid, status="completed")
    sub = batch["subtask_id"]
    require(db.exists("dataset_subtask", research_id=rid, subtask_id=sub, status="completed"))
    source = db.require("alpha_result", project_id=db.project_id, research_id=rid, result_id=chosen)
    require(source["tag_receipt_id"])
    unit = db.require("simulation_intent", research_id=rid, batch_id=bid, unit_id=source["unit_id"],
                      readback_id=source["readback_id"], kind="regular", status="READ_BACK",
                      effective_type="REGULAR", region=run["request_region"])
    selection = db.require("research_evidence", project_id=db.project_id, owner_kind="subtask",
                           owner_id=sub, kind="dataset_selection", usage_key="selection")
    decision = db.doc(selection["evidence_id"])
    require(decision["branch"] == "authorized" and decision["selection"]["result_id"] == chosen)
    previous = db.one("research_run", parent_research_id=rid, parent_subtask_id=sub)
    if previous:
        require(previous["source_result_id"] == chosen and previous["business_research_id"] == business_id
                and previous["max_iterations"] == iterations)
        return previous["research_id"]
    if research_boundary(db, run, worker["launch_id"], "branch:" + sub) is not None:
        return ""
    proof = _child_proof(db, rid, sub, source, unit)
    child = str(uuid4())
    now = db.now()
    db.insert(
        "research_run", project_id=db.project_id, task_id=run["task_id"], workspace_id=run["workspace_id"],
        research_id=child, business_research_id=business_id, parent_research_id=rid, parent_subtask_id=sub,
        source_result_id=chosen, mode="optimization", workflow="optimization", objective=run["objective"],
        request_id=run["request_id"], policy_id=run["policy_id"], plan_evidence_id=proof,
        contract_version=run["contract_version"], status="running", revision=1, created_at=now,
        updated_at=now, request_region=run["request_region"], max_iterations=iterations,
        source_alpha_id=source["alpha_id"], source_type="REGULAR",
    )
    return child


def batch_attributions(db: Records, worker, bid):
    run = authorized_run(db, worker, "attribution", bid)
    rid = run["research_id"]
    if run["mode"] not in ("case", "batch", "campaign") or not db.exists(
            "research_batch", research_id=rid, batch_id=bid, status="completed"):
        return []
    units = db.rows("simulation_intent", research_id=rid, batch_id=bid, kind="regular", status="READ_BACK")
    done = {(e["stream_id"], e["operation_id"]) for e in db.rows(
        "research_event", batch_id=bid, stream_kind="attribution", columns=("stream_id", "operation_id"))}
    return [part for unit in sorted(units, key=itemgetter("group_key"))
            for part in attribution_parts(db, unit["readback_id"])
            if (unit["readback_id"], part["position_key"]) not in done]
