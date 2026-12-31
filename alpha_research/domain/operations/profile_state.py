"""Evaluate frozen plans and their receipts without consulting mutable catalog data."""

from .common import Facts, require

DISCOVERY_STAGES = ("research_directions", "research_patterns")
EXPANDABLE_STAGES = ("field_taxonomy", "research_directions")
USABLE = ("PUBLISHED", "REUSED")
UNSETTLED_CALLS = ("IN_FLIGHT", "UNKNOWN")


def discovery_outcome(report, children, unknown_content):
    total = usable = conflicts = 0
    outcome = "UNRESOLVED"
    if isinstance(children, list):
        total = len(children)
        statuses = [obj.get("status") for obj in children if isinstance(obj, dict)]
        usable = sum(status in ("PUBLISHED", "UNCHANGED") for status in statuses)
        conflicts = statuses.count("CONFLICT")
        if report == "CONFLICT" and not usable:
            outcome = "CONFLICT"
            conflicts += 1
        elif report in ("PUBLISHED", "UNCHANGED") and total == usable + conflicts:
            if not total:
                outcome = "NO_PROPOSALS"
            elif not conflicts:
                outcome = "COMPLETE"
            else:
                outcome = "PARTIAL" if usable else "CONFLICT"
    reason = None
    if outcome == "UNRESOLVED":
        reason = "OBJECT_RECEIPTS_MISSING"
    elif unknown_content:
        reason = "UNKNOWN_CONTENT"
    elif conflicts:
        reason = "PUBLICATION_CONFLICT"
    return dict(publication_outcome=outcome, object_count=total, usable=usable, conflicts=conflicts,
                dependency_ready=outcome in ("COMPLETE", "NO_PROPOSALS") and not unknown_content,
                reason=reason)


def profile_dependency_ready(db: Facts, item):
    if item["status"] not in USABLE:
        return False
    if item["stage"] not in DISCOVERY_STAGES:
        return True
    receipt = db.doc(item["output_id"]) or {}
    return discovery_outcome(receipt.get("status"), receipt.get("publications"), False)["dependency_ready"]


def profile_outcome(db: Facts, tid):
    run = db.one("research_run", task_id=tid, workflow="research_cognition")
    if not run:
        return {}
    plan = db.require("research_plan", profile_task_id=tid)
    expected = 1 + len(db.doc(plan["manifest_id"]).get("expansions", []))
    items = db.rows("research_item", research_id=run["research_id"], stage=DISCOVERY_STAGES)
    receipts = []
    conflicts = usable = 0
    blocked = False
    for item in sorted(items, key=lambda i: DISCOVERY_STAGES.index(i["stage"])):
        if not item["output_id"]:
            continue
        receipt = db.doc(item["output_id"]) or {}
        summary = discovery_outcome(receipt.get("status"), receipt.get("publications"), item["status"] == "UNKNOWN")
        if summary["publication_outcome"] == "UNRESOLVED" or (
            "publication_outcome" in receipt and any(receipt.get(k) != v for k, v in summary.items())
        ):
            blocked = True
        usable += summary["usable"]
        conflicts += summary["conflicts"]
        receipts.append({**receipt, **summary, "stage": item["stage"]})
    if blocked:
        outcome = "UNRESOLVED"
    elif conflicts:
        outcome = "PARTIAL" if usable else "CONFLICT"
    elif len(receipts) != expected:
        outcome = "PENDING"
    else:
        outcome = "COMPLETE" if usable else "NO_PROPOSALS"
    ready = outcome in ("COMPLETE", "NO_PROPOSALS") and all(r["dependency_ready"] for r in receipts)
    statuses = {"PARTIAL": "partial", "CONFLICT": "blocked", "UNRESOLVED": "unresolved"}
    return dict(publication_outcome=outcome, receipts=receipts, usable=usable, conflicts=conflicts,
                dependency_ready=ready, task_status=statuses.get(outcome))


def _missing(items, required, expansion_id=None):
    if not isinstance(required, list) or not required:
        return True
    seen = set()
    for spec in required:
        key = spec["position_key"]
        row = items.get(key)
        if (key in seen or not row or row["status"] not in (*USABLE, "UNKNOWN")
                or row["expansion_id"] != expansion_id or row["target_id"] != spec["target_id"]
                or row["item_sha"] != spec["item_sha"]):
            return True
        seen.add(key)
    return False


def expansion_for(db: Facts, project, parent):
    return db.one("research_evidence", project_id=project, kind="profile_expansion", owner_kind="item",
                  owner_id=parent["item_id"], parent_id=parent["output_id"], source_sha=parent["proposal_sha"],
                  canonical_sha=parent["plan_sha"])


def profile_work_outstanding(db: Facts, research_id):
    run = db.one("research_run", research_id=research_id, mode="profile")
    if not run:
        return False
    if db.exists("model_call", research_id=research_id, status=UNSETTLED_CALLS):
        return True
    plan = db.require("research_plan", project_id=run["project_id"], plan_id=run["plan_id"])
    doc = db.doc(plan["manifest_id"])
    if doc.get("workflow") == "research_cognition":
        outcome = profile_outcome(db, plan["profile_task_id"])["publication_outcome"]
        # A conflict settles this plan even when a dependent expansion can no longer run.
        if outcome in ("PARTIAL", "CONFLICT"):
            return False
        if outcome in ("PENDING", "UNRESOLVED"):
            return True
    items = {i["position_key"]: i for i in db.rows("research_item", research_id=research_id, kind="profile")}
    if _missing(items, doc.get("items")) or not isinstance(doc.get("expansions", []), list):
        return True
    roots = {(i["target_id"], i["input_id"]) for i in items.values() if not i["expansion_id"]}
    for target in db.rows("plan_target", plan_id=plan["plan_id"]):
        if (target["target_id"], target["input_id"]) not in roots:
            return True
    for step in doc.get("expansions", []):
        parent = items.get(step["depends_on"])
        if (not parent or parent["stage"] not in EXPANDABLE_STAGES or parent["status"] not in USABLE
                or parent["target_id"] != step["target_id"]):
            return True
        expansion = expansion_for(db, plan["project_id"], parent)
        if not expansion or _missing(items, db.doc(expansion["evidence_id"]).get("items"), expansion["evidence_id"]):
            return True
    return False


def probe_claim_open(db: Facts, bid):
    return any(o["claimed_at"] is not None for o in db.rows("probe_observation", batch_id=bid, closed_at=None))


def admitted_targets(db: Facts, **filters):
    """Profile targets share one plan-level launch. Prestudy targets have separate receipts."""
    targets = db.rows("plan_target_link", project_id=db.project_id, **filters)
    for target in targets:
        if target["kind"] == "profile":
            target["operation_id"] = target["plan_operation_id"]
            target["task_id"] = target["profile_task_id"]
            target["task_deleted"] = target["profile_deleted_at"] is not None
        else:
            target["task_deleted"] = target["target_deleted_at"] is not None
    return targets


def require_plan_admission(db: Facts, run):
    task = db.require("research_task", task_id=run["task_id"], project_id=run["project_id"])
    if run["plan_id"] is None:
        require(run["mode"] != "profile")
        targets = db.rows("plan_target", operation_id=task["operation_id"], project_id=run["project_id"])
        require(not any(g["simulation_limit"] is not None for g in targets))
        return
    require(task["deleted_at"] is None)
    targets = [g for g in admitted_targets(db, plan_id=run["plan_id"]) if g["task_id"] == task["task_id"]]
    require(targets)
    kind = targets[0]["kind"]
    if kind == "profile":
        require(run["mode"] == "profile" and run["workflow"] == task["workflow"]
                and run["workflow"] in ("data_cognition", "research_cognition"))
    elif kind == "prestudy":
        require(run["mode"] == "field_prestudy" and run["workflow"] == "regular")
        require(any(g["input_id"] == task["input_id"] and db.exists(
            "research_evidence", evidence_id=g["input_id"], region=run["request_region"], dataset_id=g["dataset_id"]
        ) for g in targets))
    else:
        require(run["mode"] not in ("profile", "field_prestudy"))
