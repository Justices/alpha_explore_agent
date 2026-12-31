"""Keep sealed group publication and embedded optimization inputs consistent."""

from uuid import uuid4

from alpha_research.domain.simulation_limits import GROUP_SIZE
from alpha_research.simulation.platform_cache import member_fingerprints, submission_key
from alpha_research.simulation.settings import simulation_payload

from .batch_facts import dataset_review_manifest
from .common import Facts, Records, digest, encoded, require
from .probes import attach_probe


_SCOPE = ("instrument_type", "region", "delay", "universe")
_SETTINGS = _SCOPE + (
    "decay", "neutralization", "truncation", "pasteurization", "unit_handling",
    "nan_handling", "language", "visualization", "max_trade", "test_period",
)


def _same(left, right, keys):
    return all(left.get(k) == right.get(k) for k in keys)


def verify_embedded_settings(db: Facts, run, batch, unit):
    """A child may only reuse the parent's reviewed source and frozen pool."""
    parent = run["parent_research_id"]
    if unit["kind"] != "optimization" or parent is None:
        return
    result = db.require("alpha_result", result_id=run["source_result_id"], alpha_id=run["source_alpha_id"])
    source = db.require("simulation_intent", unit_id=result["unit_id"], research_id=parent,
                        status="READ_BACK", kind="regular")
    sub = db.require("dataset_subtask", subtask_id=run["parent_subtask_id"], research_id=parent)
    require(batch["pool_id"] == unit["inputs_id"])
    pool = db.require("research_evidence", evidence_id=unit["inputs_id"], kind="fields",
                      dataset_id=sub["dataset_id"], project_id=db.project_id)
    snapshot = db.require("research_evidence", evidence_id=batch["source_snapshot_id"],
                          parent_id=result["readback_id"], source_sha=source["settings_sha"],
                          dataset_id=sub["dataset_id"], project_id=db.project_id)
    require(1 <= pool["member_count"] <= 100 and _same(source, pool, _SCOPE) and _same(source, snapshot, _SCOPE))
    require(_same(unit, source, _SETTINGS + ("settings_sha",)))
    require(db.doc(run["plan_evidence_id"]) == dataset_review_manifest(db, parent, sub["subtask_id"]))


def _in_sealed_plan(db: Facts, batch, group):
    variants = [m["variant"] for m in group["members"]]
    for evidence in db.rows("research_evidence", project_id=db.project_id, owner_kind="batch",
                            owner_id=batch["batch_id"], parent_id=batch["pool_id"],
                            kind=("generation_segment", "generation_plan"), columns=("evidence_id",)):
        plan = db.doc(evidence["evidence_id"])
        if plan.get("settings") != group["settings"]:
            continue
        if any(g["key"] == group["group_key"] and g["variants"] == variants for g in plan["groups"]):
            return True
    return False


def validate_inputs(db: Facts, run, batch, group):
    kind, members, settings = group["kind"], group["members"], group["settings"]
    require(run["status"] in ("running", "recovering") and run["stop_code"] is None)
    require(db.exists("visible_run", project_id=db.project_id, research_id=run["research_id"]))
    require(isinstance(members, list) and 1 <= len(members) <= GROUP_SIZE)
    require(group["ppa"] is (kind == "regular" and bool(run["ppa"])))
    require(group["settings_sha"] == digest(encoded(settings)))
    require(settings.get("instrument_type") == "EQUITY" and settings.get("language") == "FASTEXPR"
            and settings.get("delay") in (0, 1) and 0 <= settings["truncation"] <= 1)
    require((group.get("branch_id") is not None) == (kind == "optimization"))
    if kind in ("super", "optimization"):
        require(len(members) == 1)
    require(len({m["key_sha"] for m in members}) == len(members))
    for key in ("history", "local"):
        fingerprints = [m[key] for m in members if m.get(key) is not None]
        require(len(set(fingerprints)) == len(fingerprints))
    native = batch["native_run_id"] is not None
    require(group["pool_id"] == (batch["context_id"] if native else batch["pool_id"]))
    for catalog in ("settings", "operators"):
        require(db.exists("research_evidence", project_id=db.project_id, owner_kind="batch",
                          owner_id=batch["batch_id"], kind=catalog, evidence_id=group[catalog + "_id"]))
    if native:
        inputs = db.require("research_evidence", evidence_id=batch["inputs_id"], project_id=db.project_id)
        require(inputs["universe"] is None or _same(inputs, settings, _SCOPE))
    first = members[0]["payload"]
    if kind in ("super", "optimization"):
        require(native and run["workflow"] == kind and batch["region"] == settings["region"])
        if kind == "optimization":
            require((run["source_type"] == "SUPER") == (first.get("selection") is not None))
            branch = db.require("optimization_branch", research_id=run["research_id"],
                                batch_id=batch["batch_id"], branch_id=group["branch_id"])
            require(branch["precheck_id"] and branch["candidate_sha"])
            require(all(m["payload_sha"] == branch["candidate_sha"] for m in members))
    else:
        require(run["workflow"] == "regular" and kind in ("regular", "diagnostic"))
        if kind == "regular":
            require(run["mode"] != "field_prestudy" and batch["case_id"] and _in_sealed_plan(db, batch, group))
        pool = db.require("research_evidence", project_id=db.project_id, kind="fields", evidence_id=batch["pool_id"])
        require(_same(settings, pool, _SCOPE) and group["dataset_id"] == pool["dataset_id"])
    for member in members:
        payload = member["payload"]
        require(payload == simulation_payload(payload["type"], settings, member["variant"]))
        history, local = member_fingerprints(
            payload, dataset_id=group.get("dataset_id"), settings=settings if kind in ("regular", "diagnostic") else None,
        )
        require((member.get("history"), member.get("local")) == (history, local))
    return {
        **{k: settings.get(k) for k in _SETTINGS},
        "settings_sha": group["settings_sha"], "selection": first.get("selection"), "combo": first.get("combo"),
        "selection_handling": settings.get("selectionHandling"), "selection_limit": settings.get("selectionLimit"),
        "component_activation": settings.get("componentActivation"), "branch_id": group.get("branch_id"),
    }


def record_expressions(db: Records, run, batch, unit, members, proof):
    pool_id = batch["pool_id"]
    fields = {}
    if pool_id:
        require(db.exists("research_evidence", project_id=db.project_id, kind="fields", evidence_id=pool_id))
        fields = {m["member_key"]: m["definition_sha"] for m in
                  db.rows("evidence_member", evidence_id=pool_id, columns=("member_key", "definition_sha"))}
    local = unit["kind"] in ("regular", "diagnostic")
    regular = unit["effective_type"] == "REGULAR"
    for i, member in enumerate(members, 1):
        payload = member["payload"]
        require(payload["type"] == unit["effective_type"] and member["payload_sha"] == digest(encoded(payload)))
        require(member["key_sha"] == submission_key(payload))
        expression = payload.get("regular")
        require(isinstance(expression, str) and expression.strip() if regular else expression is None)
        require(local == (member.get("local") is not None))
        require(regular == (member.get("history") is not None))
        keys = member["fields"] if pool_id else []
        require(isinstance(keys, list) and set(keys).issubset(fields))
        if local or run["parent_research_id"]:
            require(keys)
        xid = str(uuid4())
        db.insert("research_expression", expression_id=xid, research_id=run["research_id"],
                  batch_id=batch["batch_id"], unit_id=unit["unit_id"], member_count=len(members), member_no=i,
                  expression=expression, payload_sha=member["payload_sha"], key_sha=member["key_sha"],
                  history_fingerprint=member.get("history"), local_fingerprint=member.get("local"),
                  validation_status="PASS", declaration=member["variant"], evidence_id=proof, field_count=len(keys))
        for pos, key in enumerate(keys, 1):
            db.insert("expression_field", expression_id=xid, batch_id=batch["batch_id"], pool_id=pool_id,
                      field_id=key, definition_sha=fields[key], field_count=len(keys), member_pos=pos, field_role="input")
        if unit["kind"] == "diagnostic":
            observation = db.require("probe_observation", batch_id=batch["batch_id"], status="IN_FLIGHT",
                                     observation_id=member["variant"]["observation_id"], unit_id=None)
            attach_probe(db, observation, unit["unit_id"], i)
