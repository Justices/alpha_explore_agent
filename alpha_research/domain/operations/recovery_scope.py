"""Derive recoverable batches and exact member authorizations from original evidence."""

from collections import defaultdict
from dataclasses import dataclass

from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION

from .batch_facts import batch_attribution_outstanding
from .common import Facts, encoded
from .simulation_facts import member_digest


def _selection(db, sub):
    if sub:
        return db.one("research_evidence", project_id=db.project_id, owner_kind="subtask", owner_id=sub,
                      kind="dataset_selection", usage_key="selection")
    return None


def authorized_child_target(db: Facts, launch):
    if launch["command_kind"] != "batch":
        return None
    root = db.one("visible_run", project_id=db.project_id, task_id=launch["task_id"],
                  research_id=launch["research_id"], parent_research_id=None, mode="campaign")
    if not root:
        return None
    batch = db.one("research_batch", batch_id=launch["target_ref"])
    if not batch:
        return None
    rid = batch["research_id"]
    child = db.one("visible_run", research_id=rid, project_id=db.project_id, task_id=root["task_id"],
                   parent_research_id=root["research_id"], workflow="optimization",
                   contract_version=root["contract_version"])
    if not child or not db.exists("dataset_subtask", research_id=root["research_id"],
                                  subtask_id=child["parent_subtask_id"], status="completed"):
        return None
    if not db.exists("alpha_result", research_id=root["research_id"], result_id=child["source_result_id"],
                     alpha_id=child["source_alpha_id"]):
        return None
    evidence = _selection(db, child["parent_subtask_id"])
    doc = db.doc(evidence["evidence_id"]) if evidence else {}
    if doc.get("branch") != "authorized" or (doc.get("selection") or {}).get("result_id") != child["source_result_id"]:
        return None
    key = dict(research_id=rid, batch_id=batch["batch_id"])
    branches = {b["branch_id"] for b in db.rows("optimization_branch", **key) if b["precheck_id"]}
    if branches and db.exists("simulation_intent", **key, kind="optimization", status="READ_BACK", branch_id=branches):
        return rid
    return None


def disposed_positions(db: Facts, tid):
    """Revalidate each decision against its frozen group or closed probe before counting it."""
    positions = []
    for receipt in db.rows("research_evidence", project_id=db.project_id, owner_kind="disposition", owner_id=tid,
                           kind="group_disposition", contract="group_disposition_v1"):
        doc = db.doc(receipt["evidence_id"])
        request, decision = doc["input"], doc["decision"]
        if request["task_id"] != tid or request["operation_id"] != receipt["usage_key"]:
            continue
        rid, bid = request["research_id"], request["batch_id"]
        run = db.one("research_run", research_id=rid, project_id=db.project_id, task_id=tid)
        if not run or not db.exists("research_batch", research_id=rid, batch_id=bid):
            continue
        unit = db.one("simulation_intent", research_id=rid, batch_id=bid, unit_id=decision.get("unit_id"),
                      group_sha=request.get("group_sha")) or {}
        closed = (unit.get("status") in ("BLOCKED", "CANCELLED_UNSENT") and decision.get("status") == unit["status"]
                  and request.get("confirm_abandon") is True and unit["close_id"] == receipt["parent_id"]
                  and unit["revision"] == decision.get("unit_revision"))
        if not closed and run["mode"] == "field_prestudy" and request["action"] == "settle_probe":
            probe = db.one("probe_observation", batch_id=bid, observation_id=request["observation_id"],
                           status="FAILED", unit_id=unit.get("unit_id"))
            closed = probe and probe["proof_id"]
        if closed:
            positions.append(dict(research_id=rid, batch_id=bid, unit_id=unit.get("unit_id"),
                                  operation_id=receipt["usage_key"], proof_id=receipt["evidence_id"]))
    return sorted(positions, key=lambda r: r["operation_id"])


@dataclass
class RecoveryGroup:
    unit: dict
    attempts: list
    branch: dict
    members: list
    conflicts: list
    observations: list
    frozen: bool
    published_launch_id: str | None
    member_digest: str

    @property
    def last(self):
        return self.attempts[-1] if self.attempts else {}

    @property
    def valid(self):
        return (self.frozen and not self.conflicts and len(self.members) == self.unit["member_count"]
                and (self.unit["status"] != "READ_BACK" or all(m["result_id"] for m in self.members)))

    def manifest(self):
        return {
            **{k: self.unit[k] for k in ("unit_id", "group_key", "dispatch_id", "group_sha", "intent_id",
                                          "readback_id", "branch_id")},
            "unit_revision": self.unit["revision"], "attempt_launch_id": self.last.get("launch_id"),
            "attempt_id": self.last.get("attempt_id"), "branch_revision": self.branch.get("revision"),
            "precheck_id": self.branch.get("precheck_id"), "aftercheck_id": self.branch.get("aftercheck_id"),
            "members": self.members,
        }


def _by_unit(db, table, ids):
    grouped = defaultdict(list)
    for row in db.rows(table, unit_id=ids):
        grouped[row["unit_id"]].append(row)
    return grouped


def recovery_groups(db: Facts, batch_ids):
    """Load group members and attempts together so every projection uses the same facts."""
    groups = {bid: [] for bid in batch_ids}
    units = sorted(db.rows("simulation_intent", batch_id=batch_ids), key=lambda u: u["unit_id"])
    if not units:
        return groups
    ids = [u["unit_id"] for u in units]
    inputs = {e["owner_id"]: e for e in db.rows("research_evidence", project_id=db.project_id,
                                                owner_kind="unit", owner_id=ids, kind="simulation_inputs",
                                                usage_key="group", columns=("owner_id", "bytes_sha", "evidence_id"))}
    launches = {(e["batch_id"], e["dispatch_id"]): e["launch_id"] for e in db.rows(
        "research_event", batch_id=batch_ids, stream_kind="execution", columns=("batch_id", "dispatch_id", "launch_id"),
    ) if e["dispatch_id"]}
    branches = {b["branch_id"]: b for b in db.rows("optimization_branch", batch_id=batch_ids)}
    probes = _by_unit(db, "probe_observation", ids)
    expressions = _by_unit(db, "research_expression", ids)
    attempts = _by_unit(db, "submission_attempt", ids)
    attempt_ids = [t["attempt_id"] for posts in attempts.values() for t in posts]
    conflicts = defaultdict(list)
    if attempt_ids:
        for proof in db.rows("research_evidence", owner_kind="submission_attempt", owner_id=attempt_ids,
                             kind="transport_conflict", columns=("owner_id", "evidence_id")):
            conflicts[proof["owner_id"]].append(proof["evidence_id"])
    results = db.rows("alpha_result", unit_id=ids, project_id=db.project_id)
    reviews = {}
    if results:
        for review in db.rows("alpha_review", result_id=[r["result_id"] for r in results],
                              columns=("result_id", "review_no", "review_id")):
            key = review["result_id"]
            if key not in reviews or reviews[key]["review_no"] < review["review_no"]:
                reviews[key] = review
    by_member = {(r["unit_id"], r["member_no"]): r for r in results}
    for unit in units:
        uid = unit["unit_id"]
        posts = sorted(attempts[uid], key=lambda t: t["attempt_no"])
        latest = posts[-1]["attempt_id"] if posts else None
        linked = {p["member_no"]: p for p in probes[uid]}
        members = []
        ordered = sorted(expressions[uid], key=lambda m: m["member_no"])
        for expr in ordered:
            number = expr["member_no"]
            result = by_member.get((uid, number), {})
            if result.get("attempt_id") != latest or result.get("readback_id") != unit["readback_id"]:
                result = {}
            members.append(dict(member_no=number, key_sha=expr["key_sha"], result_id=result.get("result_id"),
                                alpha_id=result.get("alpha_id"), tag_receipt_id=result.get("tag_receipt_id"),
                                observation_id=linked.get(number, {}).get("observation_id"),
                                review_id=reviews.get(result.get("result_id"), {}).get("review_id")))
        details = [dict(conflict_id=eid, attempt_id=t["attempt_id"], launch_id=t["launch_id"])
                   for t in posts for eid in sorted(conflicts[t["attempt_id"]])]
        obs = [linked[n]["observation_id"] for n in sorted(linked) if linked[n]["status"] == "IN_FLIGHT"]
        frozen = uid in inputs and inputs[uid]["bytes_sha"] == unit["group_sha"]
        launch_id = launches.get((unit["batch_id"], unit["dispatch_id"]))
        groups[unit["batch_id"]].append(RecoveryGroup(
            unit, posts, branches.get(unit["branch_id"], {}), members, details, obs, frozen, launch_id, member_digest(ordered),
        ))
    return groups


def _whole_batch_steps(db, run, batch):
    if run["mode"] == "field_prestudy":
        return ["reconcile", "tag", "settle"] if batch["status"] != "completed" else []
    if batch["status"] != "completed":
        return ["reconcile", "tag", "review", "settle"]
    if run["mode"] in ("case", "batch") and batch_attribution_outstanding(db, batch["batch_id"]):
        return ["attribution", "settle"]
    return ["settle"] if run["parent_research_id"] else []


def _plans(db, run, batch, groups, abandoned):
    kind = "diagnostic" if run["mode"] == "field_prestudy" else run["workflow"]
    chosen = [group for group in groups if group.unit["kind"] == kind]
    if not chosen:
        return
    selection = _selection(db, run["parent_subtask_id"]) or {}
    base = {k: run[k] for k in ("research_id", "parent_research_id", "parent_subtask_id", "source_result_id")}
    base.update(selection_id=selection.get("evidence_id"), batch_id=batch["batch_id"], batch_revision=batch["revision"])
    ready = {g.unit["unit_id"] for g in chosen if g.unit["status"] in ("READ_BACK", "RESPONSE_RECEIVED")
             or g.last.get("status") == "SUBMITTED"}
    if ready and all(g.valid and (g.unit["unit_id"] in ready or g.unit["unit_id"] in abandoned) for g in chosen):
        steps = _whole_batch_steps(db, run, batch)
        if steps:
            yield dict(base, groups=[g.manifest() for g in chosen], steps=steps)
    for group in chosen:
        if not group.valid or group.unit["status"] != "READ_BACK":
            continue
        for member in group.members:
            if group.unit["effective_type"] == "REGULAR" and not member["tag_receipt_id"]:
                step = "tag"
            elif (kind != "diagnostic" and not member["review_id"]
                  and (kind != "optimization" or group.branch.get("aftercheck_id"))):
                step = "review"
            else:
                continue
            yield dict(base, groups=[dict(group.manifest(), members=[member])], steps=[step])


def recovery_authorizations(db: Facts, tid, groups_by_batch=None):
    groups_by_batch = groups_by_batch or {}
    abandoned = {p["unit_id"] for p in disposed_positions(db, tid)}
    actions = []
    for run in db.rows("visible_run", task_id=tid, project_id=db.project_id, contract_version=RESEARCH_CONTRACT_VERSION):
        if run["status"] == "completed":
            continue
        rid = run["research_id"]
        batches = db.rows("research_batch", research_id=rid, status=("pending", "running", "completed"))
        missing = [b["batch_id"] for b in batches if b["batch_id"] not in groups_by_batch]
        if missing:
            groups_by_batch.update(recovery_groups(db, missing))
        for batch in batches:
            bid = batch["batch_id"]
            if run["parent_research_id"]:
                command = dict(task_id=tid, command_kind="batch", target_ref=bid, research_id=run["parent_research_id"])
                if rid != authorized_child_target(db, command):
                    continue
            groups = groups_by_batch[bid]
            action = "prestudy" if run["mode"] == "field_prestudy" else "batch"
            for target in _plans(db, run, batch, groups, abandoned):
                actions.append(dict(action=action, target=target))
    return sorted(actions, key=lambda a: (a["target"]["batch_id"], -len(a["target"]["steps"]), encoded(a["target"])))
