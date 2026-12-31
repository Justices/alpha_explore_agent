"""Bind immutable Regular cases, dispatch a worker and settle verified research positions."""

from operator import itemgetter
from uuid import uuid4

from alpha_research.domain.optimization import decide_native_iteration

from .access import authorized_run
from .batch_facts import (
    batch_attribution_outstanding, batch_view, dataset_positions_complete, dataset_review_manifest,
    record_batch_dispatch, require_batch_dispatch, require_settle_ready,
)
from .boundaries import research_boundary
from .common import Records, require
from .obligations import research_work_outstanding
from .profile_state import UNSETTLED_CALLS, probe_claim_open
from .recovery_scope import disposed_positions
from .selection import dataset_selection
from .simulation_attempts import history_rejection_id

_POOL_SCOPE = ("dataset_id", "instrument_type", "region", "delay", "universe")
_DESTINATIONS = {
    "held": ("reserved",),
    "reserved": ("held", "failed", "stopped"),
    "running": ("pending", "held", "failed", "stopped"),
    "pending": ("pending", "failed", "stopped"),
}


def _first_case_pool(db, batch, business, platform):
    if batch["combination_id"] is not None:
        return None
    rid = batch["research_id"]
    cases = db.cases.find(research_id=rid, case_key=business, platform_run_id=platform,
                    combination_id=None, columns=("case_id",))
    if not cases:
        return None
    previous = db.batches.find(research_id=rid, case_id=[c["case_id"] for c in cases])
    return min((b for b in previous if b["pool_id"]), key=itemgetter("attempt_no", "batch_id"), default=None)


def dispatch_position(db: Records, worker, bid, business, platform):
    run = authorized_run(db, worker, "dispatch", bid)
    batch = db.batches.require(research_id=run["research_id"], batch_id=bid)
    snapshot = batch_view(db, batch)
    if run["mode"] == "case":
        original = _first_case_pool(db, batch, business, platform)
        if original:
            snapshot.update(frozen_pool_id=original["pool_id"], pool_batch_id=original["batch_id"])
    return snapshot


def _ordered(db, batch):
    if batch["subtask_id"] is not None:
        held = db.batches.find(subtask_id=batch["subtask_id"], status="held", columns=("round_no",))
        require(not any(b["round_no"] < batch["round_no"] for b in held))
    if batch["case_id"] is not None:
        require(not db.cases.exists(case_id=batch["case_id"], status="completed"))


def _bind_case(db, run, batch, pool_id, business, platform):
    require(batch["status"] == "reserved" and batch["case_id"] is None and batch["pool_id"] is None)
    require(business and business.strip() and platform and platform.strip())
    original = _first_case_pool(db, batch, business, platform) if run["mode"] == "case" else None
    if original:
        require(original["pool_id"] == pool_id)
    rid, cid = run["research_id"], batch["combination_id"]
    pool = db.evidence.require(project_id=db.project_id, evidence_id=pool_id,
                      kind="fields", usage_key="field-pool", owner_kind="combination" if cid else "batch",
                      owner_id=cid or (original or batch)["batch_id"])
    require(1 <= pool["member_count"] <= 100 and pool["region"] == run["request_region"])
    items = db.doc(batch["context_id"])["items"]
    require(any(all(x[k] == pool[k] for k in ("dataset_id", "region", "universe", "delay")) for x in items))
    scope = {}
    if cid:
        choice = db.combinations.require(research_id=rid, combination_id=cid,
                            subtask_id=batch["subtask_id"])
        require(choice["pool_id"] in (None, pool_id) and all(choice[k] == pool[k] for k in _POOL_SCOPE))
        if choice["pool_id"] is None:
            db.combinations.update(choice, pool_id=pool_id)
    else:
        scope = {k: pool[k] for k in _POOL_SCOPE}
    identity = dict(research_id=rid, case_key=business, platform_run_id=platform, combination_id=cid)
    case = db.cases.get(**identity, dataset_id=scope.get("dataset_id"))
    if case:
        require(case["status"] != "completed" and case["subtask_id"] == batch["subtask_id"])
        require(all(case[k] == v for k, v in scope.items()))
    else:
        case = db.cases.add(case_id=str(uuid4()), **identity, subtask_id=batch["subtask_id"],
                         inputs_id=batch["context_id"], status="running", revision=1, **scope)
    return case["case_id"]


def dispatch_regular(db: Records, worker, bid, rev, did, pool, business_case, platform_run):
    run = authorized_run(db, worker, "dispatch", bid)
    batch = db.batches.require(research_id=run["research_id"], batch_id=bid, settled_at=None)
    require(run["workflow"] == "regular" and batch["status"] in ("reserved", "running", "pending"))
    require(did and did.strip())
    replay = db.events.get(dispatch_id=did)
    if replay:
        previous = batch_view(db, batch)
        require(previous["dispatch_id"] == did and replay["launch_id"] == worker["launch_id"]
                and replay["details"]["revision"] == batch["revision"] and batch["case_id"])
        if pool is None:
            require(replay["kind"] == "regular.batch_resumed")
        else:
            require(replay["kind"] == "regular.batch_started" and pool == batch["pool_id"]
                    and previous["case_key"] == business_case and previous["platform_run_id"] == platform_run)
        return previous
    require(batch["revision"] == rev, "CATALOG_CHANGED")
    _ordered(db, batch)
    changes = {}
    if pool is not None:
        case = _bind_case(db, run, batch, pool, business_case, platform_run)
        changes.update(pool_id=pool, case_id=case)
        label = "regular.batch_started"
    else:
        require(batch["case_id"] and batch["pool_id"] and business_case is None and platform_run is None)
        launch = db.launches.require(launch_id=worker["launch_id"])
        if launch["command_kind"] not in ("batch", "prestudy") and batch["status"] != "running":
            changes["reason_code"] = None
        label = "regular.batch_resumed"
    if changes:
        now = db.now()
        batch = db.batches.update(batch, **changes, status="running", started_at=batch["started_at"] or now,
                          revision=batch["revision"] + 1, updated_at=now)
    record_batch_dispatch(db, run, batch, worker, did, label)
    return batch_view(db, batch)


def change_position(db: Records, worker, bid, rev, destination, reason):
    run = authorized_run(db, worker, "batch", bid)
    rid = run["research_id"]
    batch = db.batches.require(research_id=rid, batch_id=bid)
    require(batch["revision"] == rev, "CATALOG_CHANGED")
    require(batch["settled_at"] is None and destination in _DESTINATIONS.get(batch["status"], ()))
    require(run["workflow"] == "regular" or destination in ("failed", "stopped", "pending"))
    if destination == "reserved":
        require(reason is None)
        _ordered(db, batch)
    else:
        require(isinstance(reason, str) and reason.strip())
        if batch["started_at"]:
            require_batch_dispatch(db, rid, bid, worker["launch_id"])
    if destination == "held":
        require(batch["subtask_id"] and reason == "NO_SUBMISSION" and not probe_claim_open(db, bid))
        require(not db.intents.exists(batch_id=bid))
        require(not db.model_calls.exists(batch_id=bid, status=UNSETTLED_CALLS))
    closing = destination in ("failed", "stopped")
    if closing:
        require_settle_ready(db, bid)
    now = db.now()
    updated = db.batches.update(batch, status=destination, reason_code=reason,
                        revision=batch["revision"] + 1, updated_at=now, settled_at=now if closing else None)
    return batch_view(db, updated)


def _generation_complete(db, batch, cursor, units, report):
    rid, bid = batch["research_id"], batch["batch_id"]
    owner = dict(project_id=db.project_id, owner_kind="batch", owner_id=bid)
    plan = db.evidence.get(**owner, kind="generation_plan", usage_key="groups")
    if db.evidence.exists(**owner, kind="generation_input"):
        require(plan and plan["parent_id"] == batch["pool_id"])
    regular = [u for u in units if u["kind"] == "regular"]
    measured = [u for u in regular if u["status"] == "READ_BACK"]
    rejected = {u["group_key"]: history_rejection_id(db, u) for u in regular if u["status"] != "READ_BACK"}
    require(all(rejected.values()))
    if plan:
        groups = db.doc(plan["evidence_id"])["groups"]
        require(sorted((g["key"], len(g["variants"])) for g in groups)
                == sorted((u["group_key"], u["member_count"]) for u in regular))
    if rejected:
        require(plan and cursor == sum(u["member_count"] for u in measured))
    outcome = "admitted_families" if measured else "no_selected_hypothesis"
    require(report.get("generation_outcome") == outcome and report.get("generation_complete") is True)
    attribution = None
    if measured:
        attribution = "pending" if batch_attribution_outstanding(db, bid) else "complete"
    document = dict(report, research_id=rid, batch_id=bid, generation_cursor=cursor)
    if rejected:
        document["history_rejections"] = rejected
    proof = db.proof("batch", bid, "generation", "generation_complete", document, batch["pool_id"])
    return dict(generation_id=proof, generation_outcome=outcome, attribution_status=attribution)


def _require_native_receipts(db, run, batch, worker, units, report):
    measured = [u for u in units if u["kind"] == run["workflow"] and u["status"] == "READ_BACK"]
    require(measured)
    if run["workflow"] == "optimization":
        for unit in measured:
            branch = db.branches.require(research_id=run["research_id"],
                                batch_id=batch["batch_id"], branch_id=unit["branch_id"])
            require(branch["aftercheck_id"])
    if "iteration_decision" not in report:
        return
    decision = report["iteration_decision"]
    require(decision.get("action") in ("stop", "continue") and decision.get("reason", "").strip())
    review = db.reviews.require(project_id=db.project_id, review_id=report["review"])
    require(any(u["member_count"] == 1 and db.results.exists(research_id=run["research_id"], unit_id=u["unit_id"], readback_id=u["readback_id"],
        project_id=db.project_id, result_id=review["result_id"]) for u in measured))
    if decision["action"] == "continue":
        expected = decide_native_iteration(
            review, iteration=batch["attempt_no"], limit=run["max_iterations"],
            child=run["parent_research_id"] is not None,
            recovery_only=db.launches.exists(launch_id=worker["launch_id"], command_kind="batch"),
        )
        require(decision == expected)


def complete_position(db: Records, worker, bid, rev, cursor_no, report):
    run = authorized_run(db, worker, "settle", bid)
    rid = run["research_id"]
    batch = db.batches.require(research_id=rid, batch_id=bid)
    if batch["status"] == "completed" and batch["generation_cursor"] == cursor_no and batch["outcome"] == report:
        return batch_view(db, batch)
    require(batch["revision"] == rev and batch["status"] in ("running", "pending"))
    require(batch["generation_cursor"] <= cursor_no and isinstance(report, dict) and report)
    require_batch_dispatch(db, rid, bid, worker["launch_id"])
    units = require_settle_ready(db, bid)
    regular = [u["unit_id"] for u in units if u["effective_type"] == "REGULAR"]
    require(not regular or not db.results.exists(unit_id=regular, tag_receipt_id=None))
    require(not any(d["research_id"] == rid and d["batch_id"] == bid for d in disposed_positions(db, run["task_id"])))
    changes = {}
    native = run["workflow"] in ("optimization", "super")
    if native:
        _require_native_receipts(db, run, batch, worker, units, report)
    else:
        require("iteration_decision" not in report)
        if run["mode"] in ("case", "campaign", "batch"):
            changes = _generation_complete(db, batch, cursor_no, units, report)
    now = db.now()
    closed = db.batches.update(batch, status="completed", generation_cursor=cursor_no,
                       revision=batch["revision"] + 1, updated_at=now, settled_at=now,
                       outcome=report, reason_code=None, **changes)
    response = batch_view(db, closed)
    if native and run["parent_research_id"] is None:
        response["research_stop"] = research_boundary(db, run, worker["launch_id"], "review:" + bid)
    return response


def _complete_dataset(db, run, sub):
    rid = run["research_id"]
    require(dataset_positions_complete(db, rid, sub))
    require(all(b["status"] == "completed" for b in db.batches.find(research_id=rid, subtask_id=sub)))
    dataset = db.subtasks.require(research_id=rid, subtask_id=sub)
    if dataset["status"] != "completed":
        db.subtasks.update(dataset, status="completed", revision=dataset["revision"] + 1)
    manifest = dataset_review_manifest(db, rid, sub)
    prior = db.evidence.get(project_id=db.project_id, owner_kind="subtask",
                   owner_id=sub, kind="dataset_review", usage_key="review")
    if prior:
        proof = prior["evidence_id"]
        require(db.doc(proof) == manifest)
    else:
        proof = db.proof("subtask", sub, "review", "dataset_review", manifest, run["request_id"])
    return manifest, proof


def complete_scope(db: Records, worker, bid):
    run = authorized_run(db, worker, "settle", bid)
    rid = run["research_id"]
    batch = db.batches.require(research_id=rid, batch_id=bid, status="completed")
    sub = batch["subtask_id"]
    manifest = proof = None
    if sub is not None:
        manifest, proof = _complete_dataset(db, run, sub)
    else:
        require(not research_work_outstanding(db, rid))
    for case in db.cases.find(research_id=rid, subtask_id=sub):
        if case["status"] != "completed":
            require(not research_work_outstanding(db, rid, case["case_id"]))
            db.cases.update(case, status="completed", revision=case["revision"] + 1)
    if run["parent_research_id"] is not None:
        if run["status"] != "completed":
            db.runs.update(run, status="completed", revision=run["revision"] + 1, updated_at=db.now())
        research_boundary(db, run, worker["launch_id"], "child:" + rid)
    response = {"batch_id": bid, "subtask_id": sub, "manifest": manifest, "proof_id": proof}
    if sub is not None:
        response.update(dataset_selection(db, worker, bid))
    return response
