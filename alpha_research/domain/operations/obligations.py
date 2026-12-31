"""Outstanding work, partial outcomes and the original stopping evidence."""

from .batch_facts import (UNFINISHED_INTENTS, batch_attribution_outstanding, campaign_is_continuous,
                          dataset_positions_complete)
from .profile_state import UNSETTLED_CALLS, probe_claim_open, profile_work_outstanding


def task_ids_with_unsettled_external(db, tids):
    tids = list(tids)
    if not tids:
        return set()
    attempts = db.rows("submission_attempt", task_id=tids,
                       columns=("task_id", "attempt_id", "settled_at", "intent_id", "status"))
    pending = {a["task_id"] for a in attempts if a["settled_at"] is None}
    owners = {a["attempt_id"]: a["task_id"] for a in attempts}
    if owners:
        pending.update(owners[e["owner_id"]] for e in db.rows(
            "research_evidence", owner_kind="submission_attempt", kind="transport_conflict", owner_id=list(owners)))
    runs = {r["research_id"]: r["task_id"] for r in db.rows(
        "research_run", task_id=tids, columns=("research_id", "task_id"))}
    if not runs:
        return pending
    ids = list(runs)
    pending.update(runs[c["research_id"]] for c in db.rows(
        "model_call", research_id=ids, status=UNSETTLED_CALLS, columns=("research_id",)))
    failed = {a["intent_id"] for a in attempts if a["status"] == "TERMINAL_FAILURE"}
    pending.update(runs[u["research_id"]] for u in db.rows(
        "simulation_intent", research_id=ids, status=UNFINISHED_INTENTS,
        columns=("intent_id", "research_id")) if u["intent_id"] not in failed)
    untagged = {x["result_id"]: x for x in db.rows("alpha_result", research_id=ids, tag_receipt_id=None,
                                                   columns=("research_id", "result_id", "readback_id"))}
    if untagged:
        for e in db.rows("research_evidence", owner_kind="result", kind="tag_attempt", owner_id=list(untagged)):
            row = untagged[e["owner_id"]]
            if row["readback_id"] == e["parent_id"]:
                pending.add(runs[row["research_id"]])
    batches = {b["batch_id"]: runs[b["research_id"]] for b in db.rows(
        "research_batch", research_id=ids, columns=("research_id", "batch_id"))}
    if batches:
        pending.update(batches[o["batch_id"]] for o in db.rows("probe_observation", batch_id=list(batches),
                       closed_at=None, columns=("batch_id", "claimed_at")) if o["claimed_at"] is not None)
    return pending


def task_has_unsettled_external(db, tid):
    return tid in task_ids_with_unsettled_external(db, [tid])


def _batch_due(db, run, batch):
    return (batch["settled_at"] is None or probe_claim_open(db, batch["batch_id"])
            or (batch["status"] == "completed" and run["workflow"] == "regular"
                and batch_attribution_outstanding(db, batch["batch_id"])))


def _selection(db, run, subtask):
    return db.one("research_evidence", project_id=run["project_id"], owner_kind="subtask",
                  owner_id=subtask["subtask_id"], usage_key="selection", kind="dataset_selection")


def _campaign_due(db, run):
    rid = run["research_id"]
    if campaign_is_continuous(db, rid):
        return True
    children = db.rows("research_run", parent_research_id=rid)
    if any(research_work_outstanding(db, c["research_id"]) for c in children):
        return True
    completed = {c["parent_subtask_id"] for c in children if c["status"] == "completed"}
    datasets = db.rows("dataset_subtask", research_id=rid)
    for row in datasets:
        sid = row["subtask_id"]
        if row["status"] != "completed" or not dataset_positions_complete(db, rid, sid):
            return True
        proof = _selection(db, run, row)
        if not proof or (db.doc(proof["evidence_id"]).get("branch") == "authorized" and sid not in completed):
            return True
    return not datasets


def research_work_outstanding(db, rid, case_id=None):
    run = db.require("research_run", research_id=rid)
    scope = {} if case_id is None else {"case_id": case_id}
    batches = db.rows("research_batch", research_id=rid, **scope)
    calls = {} if case_id is None else {"batch_id": [b["batch_id"] for b in batches]}
    if db.exists("model_call", research_id=rid, status=UNSETTLED_CALLS, **calls):
        return True
    if any(_batch_due(db, run, b) for b in batches):
        return True
    if case_id is not None:
        return not batches
    if run["mode"] == "profile":
        return profile_work_outstanding(db, rid)
    if run["mode"] == "campaign":
        return _campaign_due(db, run)
    if not batches:
        return True
    if run["workflow"] in ("super", "optimization") and len(batches) < run["max_iterations"]:
        return not any(((b["outcome"] or {}).get("iteration_decision") or {}).get("action") == "stop"
                       for b in batches)
    return run["mode"] in ("batch", "case", "field_prestudy") and len(batches) < (run["campaign_batch_limit"] or 0)


def task_has_unsettled(db, tid):
    runs = db.rows("research_run", task_id=tid)
    return not runs or task_has_unsettled_external(db, tid) or any(
        research_work_outstanding(db, run["research_id"]) for run in runs)


def research_stop(db, tid):
    root = db.one("research_run", task_id=tid, parent_research_id=None)
    if root:
        proof = db.one("research_evidence", project_id=root["project_id"], owner_kind="research",
                       owner_id=root["research_id"], parent_id=root["request_id"],
                       usage_key="research-stop", kind="research_stop")
        if proof:
            return dict(db.doc(proof["evidence_id"]), stop_id=proof["evidence_id"])


def research_obligation_refs(db, tid):
    refs = []
    for run in db.rows("research_run", task_id=tid):
        rid = run["research_id"]
        if run["parent_research_id"] and run["status"] != "completed":
            refs.append("child:" + rid)
        for b in db.rows("research_batch", research_id=rid):
            if b["status"] in ("failed", "stopped") or _batch_due(db, run, b):
                refs.append("batch:" + b["batch_id"])
        for c in db.rows("model_call", research_id=rid, status=UNSETTLED_CALLS):
            refs.append("model:" + c["call_id"])
        if run["mode"] == "campaign":
            for d in db.rows("dataset_subtask", research_id=rid):
                if ((d["status"] != "completed" or not _selection(db, run, d))
                        and dataset_positions_complete(db, rid, d["subtask_id"])):
                    refs.append("dataset:" + d["subtask_id"])
    for a in db.rows("submission_attempt", task_id=tid, settled_at=None):
        refs.append("attempt:" + a["attempt_id"])
    if task_has_unsettled_external(db, tid):
        refs.append("external:" + tid)
    return sorted(refs)


def research_partial_allowed(db, tid, reason):
    stop = research_stop(db, tid)
    return bool(stop and stop["reason_code"] == reason and task_has_unsettled(db, tid)
                and not research_obligation_refs(db, tid)
                and db.exists("research_task", task_id=tid, stop_requested_at=None))
