"""Campaign progress, Dataset decisions and unresolved work at their original granularity."""

from collections import Counter

from .batch_facts import Schedule, batch_views, combination_progress
from .common import Facts

CAMPAIGN_AREAS = ("batches", "combinations", "subtasks", "reviews", "selected_datasets",
                  "unselected_datasets", "unresolved")


def latest_reviews(db, results):
    if not results:
        return {}
    reviews = db.rows("alpha_review", project_id=db.project_id, result_id=[x["result_id"] for x in results],
                      columns=("result_id", "review_id", "review_no", "candidate_status", "preferred_status"))
    latest = {}
    for review in reviews:
        rid = review["result_id"]
        if rid not in latest or review["review_no"] > latest[rid]["review_no"]:
            latest[rid] = review
    return latest


def _qualifications(db, schedule):
    batches = {b["batch_id"]: b for b in schedule.positions if b["subtask_id"] in schedule.datasets}
    if not batches:
        return
    units = db.rows("simulation_intent", research_id=schedule.run["research_id"], batch_id=list(batches),
                    kind="regular", status="READ_BACK", columns=("unit_id", "batch_id"))
    by_unit = {u["unit_id"]: batches[u["batch_id"]] for u in units}
    results = db.rows("alpha_result", project_id=db.project_id, research_id=schedule.run["research_id"],
                      unit_id=list(by_unit), columns=("unit_id", "alpha_id", "result_id", "readback_id"))
    latest = latest_reviews(db, results)
    for result in results:
        batch = by_unit[result["unit_id"]]
        review = latest.get(result["result_id"], {})
        if not review:
            reason = "AUDIT_MISSING"
        elif review["candidate_status"] == "EVALUATION_PENDING":
            reason = "CANDIDATE_EVIDENCE_PENDING"
        elif review["preferred_status"] == "PENDING_PREFERRED":
            reason = "PREFERRED_EVIDENCE_PENDING"
        else:
            continue
        yield result["result_id"], dict(
            ordinal=batch["attempt_no"], kind="qualification", alpha_id=result["alpha_id"],
            dataset_id=schedule.datasets[batch["subtask_id"]]["dataset_id"],
            status=review.get("candidate_status", "EVALUATION_PENDING"), batch_id=batch["batch_id"],
            review_id=review.get("review_id"), evidence_id=result["readback_id"], reason=reason)


def _batches(db, schedule, area):
    counts = Counter()
    if area == "batches":
        for unit in db.rows("simulation_intent", research_id=schedule.run["research_id"], columns=("batch_id", "member_count")):
            counts[unit["batch_id"]] += unit["member_count"]
    views = batch_views(db, schedule, schedule.positions)
    for batch, view in zip(schedule.positions, views):
        bid = batch["batch_id"]
        view["ordinal"] = batch["attempt_no"]
        if area == "batches":
            yield bid, dict(view, attempt=batch["attempt_no"], attempt_status=batch["status"],
                            generation_outcome=batch["generation_outcome"], published_expressions=counts[bid])
        elif not batch["settled_at"] or view["attribution"] in ("pending", "partial", "unresolved"):
            reason = "BATCH_OUTSTANDING" if not batch["settled_at"] else "ATTRIBUTION_OUTSTANDING"
            yield bid, dict(view, kind="batch", reason=batch["reason_code"] or reason)


def _combinations(db, rid):
    for combo in combination_progress(db, research_id=rid):
        status = "unexamined"
        if combo["attempts"]:
            status = "pending" if combo["held_positions"] or combo["unresolved_batches"] else "settled"
        yield combo["combination_id"], dict(
            ordinal=combo["item_index"], dataset_id=combo["dataset_id"], region=combo["region"], delay=combo["delay"],
            universe=combo["universe"], category=combo["category_id"], combination_id=combo["combination_id"],
            attempts=combo["attempts"], status=status)


def _unresolved(dataset, decision, child):
    if dataset["status"] != "completed":
        return dataset["reason"] or "DATASET_VISITS_OUTSTANDING"
    if not decision:
        return "DATASET_REVIEW_PENDING"
    if decision.get("branch") == "authorized" and child.get("status") != "completed":
        return "OPTIMIZATION_BRANCH_OUTSTANDING"
    return None


def _dataset_rows(db, schedule, area):
    if not schedule.datasets:
        return
    proofs = db.rows("research_evidence", project_id=db.project_id, owner_kind="subtask", kind="dataset_selection",
                     owner_id=list(schedule.datasets), usage_key="selection", columns=("owner_id", "evidence_id"))
    decisions = {e["owner_id"]: e["evidence_id"] for e in proofs}
    db.prefetch(decisions.values())
    children = {r["parent_subtask_id"]: r for r in db.rows(
        "research_run", project_id=db.project_id, parent_research_id=schedule.run["research_id"],
        columns=("research_id", "parent_subtask_id", "status"))}
    for sub, dataset in schedule.datasets.items():
        proof = decisions.get(sub)
        decision = db.doc(proof) if proof else {}
        child = children.get(sub, {})
        details = dict(ordinal=dataset["position"], dataset_id=dataset["dataset_id"], review_id=proof)
        if area == "subtasks":
            yield sub, dict(**details, status=dataset["status"], subtask_id=sub, reason=dataset["reason"],
                            attempt_limit=dataset["attempt_limit"], expected_visits=schedule.expected(sub),
                            branch=decision.get("branch"), child_id=child.get("research_id"), child_status=child.get("status"))
        elif area == "reviews" and proof:
            yield sub, dict(decision, ordinal=dataset["position"], review_id=proof, child_id=child.get("research_id"),
                            child_status=child.get("status"))
        elif area == "selected_datasets" and decision.get("selection") is not None:
            yield sub, dict(decision["selection"], **details, reason=decision.get("selection_reason"),
                            branch=decision.get("branch"), child_status=child.get("status"))
        elif area == "unselected_datasets" and proof:
            missing = decision.get("unselected") or ([{}] if decision.get("selection") is None else [])
            for item in missing:
                yield sub + ":" + (item.get("result_id") or "none"), dict(
                    item, **details, reason=item.get("reason") or decision.get("selection_reason"))
        elif area == "unresolved":
            reason = _unresolved(dataset, decision, child)
            if reason:
                yield sub, dict(**details, status=dataset["status"], child_status=child.get("status"), reason=reason)


def campaign_rows(db: Facts, run, area):
    if area == "combinations":
        yield from _combinations(db, run["research_id"])
        return
    schedule = Schedule(db, run)
    if area != "batches":
        yield from _dataset_rows(db, schedule, area)
    if area == "unresolved":
        yield from _qualifications(db, schedule)
    if area in ("batches", "unresolved"):
        yield from _batches(db, schedule, area)
